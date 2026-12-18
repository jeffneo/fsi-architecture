"""Load, validate and compile the graph ontology document (docs/adr/000).

Two validation layers:
1. The vendored Neo4j Ontology Graph Specification JSON Schema.
2. Reference rules the schema cannot express (ids, columns, constraints, tool queries).

Usage: python -m graph.ontology [--ddl]
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

import jsonschema
import yaml

ROOT = Path(__file__).resolve().parents[1]
DOC_PATH = ROOT / "contracts/ontology/connected-finance.yaml"
SCHEMA_DIR = ROOT / "contracts/ontology/schema"
SUPPORTED_SCHEMAS = {
    "https://neo4j.com/docs/ontology-graph-spec/3.0.0/schema.json": SCHEMA_DIR / "ogs-3.0.0.schema.json",
}
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class OntologyError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Statement:
    name: str
    cypher: str
    kind: str  # constraint | index


@dataclass
class Ontology:
    doc: dict
    path: Path = DOC_PATH
    problems: list[str] = field(default_factory=list)

    # ---------- loading ----------
    @classmethod
    def load(cls, path: Path = DOC_PATH) -> Ontology:
        return cls(yaml.safe_load(path.read_text()), path)

    @property
    def nodes(self) -> dict:
        return self.doc.get("nodes", {})

    @property
    def relationships(self) -> dict:
        return self.doc.get("relationships", {})

    @property
    def extensions(self) -> dict:
        return self.doc.get("extensions", {})

    @property
    def tables(self) -> dict:
        return self.extensions.get("data_source_tables", {})

    @property
    def tools(self) -> dict:
        return self.extensions.get("tools", {})

    def mappings(self, name: str = "seed") -> list[dict]:
        return self.extensions.get("data_source_mappings", {}).get(name, [])

    def label(self, node_id: str) -> str:
        n = self.nodes[node_id]
        return n.get("label") or n["labels"]["identifier"]

    def implied_labels(self, node_id: str) -> list[str]:
        return list(self.nodes[node_id].get("labels", {}).get("implied", []))

    def key(self, node_id: str) -> list[str]:
        for c in self.nodes[node_id].get("constraints", {}).values():
            if c["type"] == "KEY":
                return list(c["properties"])
        for name, p in self.nodes[node_id].get("properties", {}).items():
            if p.get("key"):
                return [name]
        raise KeyError(f"node {node_id} has no KEY constraint")

    @cached_property
    def all_labels(self) -> set[str]:
        out = set()
        for nid, n in self.nodes.items():
            out.add(self.label(nid))
            labels = n.get("labels", {})
            out.update(labels.get("implied", []))
            out.update(labels.get("optional", []))
        return out

    @cached_property
    def all_rel_types(self) -> set[str]:
        return {r["type"] for r in self.relationships.values()}

    # ---------- validation ----------
    def validate(self) -> Ontology:
        problems: list[str] = []
        schema_url = str(self.doc.get("schema", "")).rstrip("/")
        schema_file = SUPPORTED_SCHEMAS.get(schema_url)
        if schema_file is None:
            problems.append(f"schema {schema_url!r} is not a pinned, supported version: {sorted(SUPPORTED_SCHEMAS)}")
        else:
            schema = json.loads(schema_file.read_text())
            validator = jsonschema.Draft202012Validator(schema)
            for err in sorted(validator.iter_errors(self.doc), key=lambda e: list(e.absolute_path)):
                where = "/".join(str(p) for p in err.absolute_path) or "<root>"
                problems.append(f"schema: {where}: {err.message[:200]}")
        if not problems:
            problems += self._reference_rules()
        self.problems = problems
        if problems:
            raise OntologyError(problems)
        return self

    def _reference_rules(self) -> list[str]:
        p: list[str] = []
        seen_labels: dict[str, str] = {}
        for nid, n in self.nodes.items():
            props = n.get("properties", {})
            label = self.label(nid)
            if not label:
                p.append(f"node {nid}: no identifying label")
            elif label in seen_labels:
                p.append(f"node {nid}: label {label} already identifies node {seen_labels[label]}")
            else:
                seen_labels[label] = nid
            for lab in [label, *self.implied_labels(nid)]:
                if lab and not _IDENT.match(lab):
                    p.append(f"node {nid}: label {lab!r} is not a plain identifier")
            for name, prop in props.items():
                if not _IDENT.match(name):
                    p.append(f"node {nid}: property {name!r} is not a plain identifier")
                if prop.get("one_of") and prop.get("type") != "STRING":
                    p.append(f"node {nid}.{name}: one_of requires type STRING")
            for cid, c in n.get("constraints", {}).items():
                for cp in c["properties"]:
                    if cp not in props:
                        p.append(f"node {nid} constraint {cid}: unknown property {cp}")
            for iid, idx in n.get("extensions", {}).get("indexes", {}).items():
                for ip in [*idx["properties"], *(idx.get("custom") or {}).get("filter_properties", [])]:
                    if ip not in props:
                        p.append(f"node {nid} index {iid}: unknown property {ip}")
                if idx["type"] == "VECTOR" and (len(idx["properties"]) != 1
                                                or props.get(idx["properties"][0], {}).get("type") != "LIST<FLOAT>"):
                    p.append(f"node {nid} index {iid}: a VECTOR index covers one LIST<FLOAT> property")
            try:
                self.key(nid)
            except KeyError as e:
                p.append(str(e))
        for rid, r in self.relationships.items():
            if not _IDENT.match(r["type"]):
                p.append(f"relationship {rid}: type {r['type']!r} is not a plain identifier")
            for end in ("from", "to"):
                target = r[end].get("node")
                if target not in self.nodes:
                    p.append(f"relationship {rid}: {end} node {target!r} is not defined")
                lo, hi, exact = r[end].get("min_count"), r[end].get("max_count"), r[end].get("count")
                if exact is not None and (lo is not None or hi is not None):
                    p.append(f"relationship {rid}.{end}: set count or min/max, not both")
            props = r.get("properties", {})
            for cid, c in r.get("constraints", {}).items():
                for cp in c["properties"]:
                    if cp not in props:
                        p.append(f"relationship {rid} constraint {cid}: unknown property {cp}")
        try:
            self.statements()
        except OntologyError as e:
            p += e.problems
        p += self._mapping_rules()
        p += self._tool_rules()
        return p

    def _mapping_rules(self) -> list[str]:
        p: list[str] = []
        for list_name, maps in self.extensions.get("data_source_mappings", {}).items():
            seen_ids: list[str] = []
            for i, m in enumerate(maps):
                where = f"mappings.{list_name}[{i}]"
                mid = m.get("id")
                if mid:
                    if mid in seen_ids:
                        p.append(f"{where}: duplicate mapping id {mid}")
                    seen_ids.append(mid)
                if m.get("depends_on") and m["depends_on"] not in seen_ids[:-1]:
                    p.append(f"{where}: depends_on {m['depends_on']} is not an earlier mapping")
                table = self.tables.get(m["table"])
                if table is None:
                    p.append(f"{where}: table {m['table']} is not defined")
                    continue
                cols = {c["name"] for c in table.get("columns", [])}
                if m["type"] == "NODE":
                    target = self.nodes.get(m["node"])
                    if target is None:
                        p.append(f"{where}: node {m['node']} is not defined")
                        continue
                elif m["type"] == "RELATIONSHIP":
                    target = self.relationships.get(m["relationship"])
                    if target is None:
                        p.append(f"{where}: relationship {m['relationship']} is not defined")
                        continue
                    for end, key in (("from", "from_node_identifier"), ("to", "to_node_identifier")):
                        node_id = target[end]["node"]
                        if node_id not in self.nodes:
                            continue  # reported by the relationship rules
                        idents = m.get(key, [])
                        used = [x.get("node_property") for x in idents]
                        if sorted(used) != sorted(self.key(node_id)):
                            p.append(f"{where}: {key} must cover the KEY of {node_id} {self.key(node_id)}, got {used}")
                        for x in idents:
                            if x["relationship_column"] not in cols:
                                p.append(f"{where}: {key} column {x['relationship_column']} not in table")
                    if target["from"]["node"] == target["to"]["node"] and target["from"]["node"]:
                        pass
                else:
                    continue
                props = target.get("properties", {})
                for prop, pm in m.get("properties", {}).items():
                    if prop not in props:
                        p.append(f"{where}: property {prop} is not defined on the target")
                    if pm["column"] not in cols:
                        p.append(f"{where}: column {pm['column']} not in table {m['table']}")
                for ip in m.get("identifying_properties", []):
                    if ip not in m.get("properties", {}):
                        p.append(f"{where}: identifying property {ip} is not mapped")
                missing = [k for k, v in props.items() if v.get("must_exist") and k not in m.get("properties", {})]
                if missing:
                    p.append(f"{where}: required properties not mapped: {missing}")
        return p

    def _tool_rules(self) -> list[str]:
        p: list[str] = []
        for tid, tool in self.all_tools().items():
            q = tool["query"]
            used_params = set(re.findall(r"\$([A-Za-z_][A-Za-z0-9_]*)", q))
            declared = set(tool.get("parameters", {}))
            if used_params - declared:
                p.append(f"tool {tid}: parameters used but not declared: {sorted(used_params - declared)}")
            if declared - used_params:
                p.append(f"tool {tid}: parameters declared but not used: {sorted(declared - used_params)}")
            labels, types = cypher_labels_and_types(q)
            if labels - self.all_labels:
                p.append(f"tool {tid}: labels not in the ontology: {sorted(labels - self.all_labels)}")
            if types - self.all_rel_types:
                p.append(f"tool {tid}: relationship types not in the ontology: {sorted(types - self.all_rel_types)}")
            # a dotted name is a procedure or function (gds.graph.drop), not a clause; read tools also run in read
            # transactions, so the database refuses a write either way
            if tool["type"] == "CANONICAL_READ_QUERY" and re.search(
                r"(?<!\.)\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|LOAD\s+CSV|CALL\s*\{)\b", q, re.IGNORECASE
            ):
                p.append(f"tool {tid}: a read query contains a write clause")
        return p

    def all_tools(self) -> dict:
        tools = dict(self.tools)
        for coll in (self.nodes, self.relationships):
            for o in coll.values():
                for tid, t in o.get("extensions", {}).get("tools", {}).items():
                    if tid in tools:
                        self.problems.append(f"tool id {tid} defined twice")
                    tools[tid] = t
        return tools

    # ---------- compilation ----------
    def statements(self) -> list[Statement]:
        """Constraint and index DDL, deduplicated by name. Shorthand (must_exist/unique/key) is expanded."""
        out: dict[str, Statement] = {}
        problems: list[str] = []

        def add(stmt: Statement):
            prev = out.get(stmt.name)
            if prev and prev.cypher != stmt.cypher:
                problems.append(f"constraint/index name {stmt.name} has two definitions")
            out[stmt.name] = stmt

        for nid, n in self.nodes.items():
            label = self.label(nid)
            pat = f"(n:{label})"
            props = n.get("properties", {})
            for cid, c in n.get("constraints", {}).items():
                name = c.get("name") or f"{nid}_{cid}"
                add(Statement(name, _constraint(name, pat, "n", c["type"], c["properties"], props, rel=False), "constraint"))
            for pname, prop in props.items():
                if prop.get("must_exist"):
                    nm = f"{nid}_{pname}_exists"
                    add(Statement(nm, _constraint(nm, pat, "n", "EXISTS", [pname], props, False), "constraint"))
                if prop.get("unique"):
                    nm = f"{nid}_{pname}_unique"
                    add(Statement(nm, _constraint(nm, pat, "n", "UNIQUE", [pname], props, False), "constraint"))
                if prop.get("type"):
                    nm = f"{nid}_{pname}_type"
                    add(Statement(nm, _constraint(nm, pat, "n", "PROPERTY_TYPE", [pname], props, False), "constraint"))
            for iid, idx in n.get("extensions", {}).get("indexes", {}).items():
                name = idx.get("name") or f"{nid}_{iid}"
                lab = idx["labels"][0]
                if idx["type"] == "VECTOR":
                    add(Statement(name, _vector_index(name, lab, idx), "index"))
                    continue
                plist = ", ".join(f"n.{x}" for x in idx["properties"])
                add(Statement(name, f"CREATE {idx['type']} INDEX {name} IF NOT EXISTS FOR (n:{lab}) ON ({plist})", "index"))
        for rid, r in self.relationships.items():
            rtype = r["type"]
            pat = f"()-[r:{rtype}]-()"
            props = r.get("properties", {})
            slug = rtype.lower()
            for cid, c in r.get("constraints", {}).items():
                name = c.get("name") or f"{rid}_{cid}"
                add(Statement(name, _constraint(name, pat, "r", c["type"], c["properties"], props, rel=True), "constraint"))
            for pname, prop in props.items():
                if prop.get("must_exist"):
                    nm = f"rel_{slug}_{pname}_exists"
                    add(Statement(nm, _constraint(nm, pat, "r", "EXISTS", [pname], props, True), "constraint"))
                if prop.get("type"):
                    nm = f"rel_{slug}_{pname}_type"
                    add(Statement(nm, _constraint(nm, pat, "r", "PROPERTY_TYPE", [pname], props, True), "constraint"))
        # Neo4j treats IF NOT EXISTS as satisfied by an equivalent schema object under another name, so two names
        # for one definition would make migrate report a creation every run while the second name never exists.
        by_body: dict[str, str] = {}
        for st in out.values():
            body = st.cypher.split(" IF NOT EXISTS ", 1)[1]
            if body in by_body and by_body[body] != st.name:
                problems.append(f"{st.name} and {by_body[body]} define the same {st.kind}; give them one name")
            by_body.setdefault(body, st.name)
        if problems:
            raise OntologyError(problems)
        return sorted(out.values(), key=lambda s: (s.kind != "constraint", s.name))

    def property_types(self, kind: str, target_id: str) -> dict[str, dict]:
        coll = self.nodes if kind == "NODE" else self.relationships
        return coll[target_id].get("properties", {})


def _constraint(name, pattern, var, ctype, props, prop_defs, rel: bool) -> str:
    cols = ", ".join(f"{var}.{x}" for x in props)
    head = f"CREATE CONSTRAINT {name} IF NOT EXISTS FOR {pattern} REQUIRE "
    if ctype == "KEY":
        return head + f"({cols}) IS {'RELATIONSHIP' if rel else 'NODE'} KEY"
    if ctype == "UNIQUE":
        return head + f"({cols}) IS UNIQUE"
    if ctype == "EXISTS":
        return head + f"{var}.{props[0]} IS NOT NULL"
    if ctype == "PROPERTY_TYPE":
        return head + f"{var}.{props[0]} IS :: {_cypher_type(prop_defs[props[0]]['type'])}"
    raise ValueError(ctype)


_STRINGS = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")


def _vector_index(name: str, label: str, idx: dict) -> str:
    """Vector index with filter properties (searched with Cypher 25 SEARCH ... WHERE, so access filters apply inside
    the index lookup). No fixed dimension: the configured embedder decides it, and embeddingModel keeps them apart."""
    with_ = ", ".join(f"n.{x}" for x in (idx.get("custom") or {}).get("filter_properties", []))
    sim = (idx.get("options") or {}).get("vector.similarity_function", "cosine")
    return (f"CREATE VECTOR INDEX {name} IF NOT EXISTS FOR (n:{label}) ON n.{idx['properties'][0]}"
            + (f" WITH [{with_}]" if with_ else "")
            + f" OPTIONS {{indexConfig: {{`vector.similarity_function`: '{sim}'}}}}")


def _cypher_type(t: str) -> str:
    """Neo4j list type constraints need non-null inner types: LIST<STRING> becomes LIST<STRING NOT NULL>."""
    if t.startswith("LIST<") and t.endswith(">"):
        return f"LIST<{t[5:-1]} NOT NULL>"
    return t


def cypher_labels_and_types(query: str) -> tuple[set[str], set[str]]:
    """Best-effort extraction of node labels and relationship types used in a Cypher pattern."""
    q = _STRINGS.sub("''", query)
    labels: set[str] = set()
    for m in re.finditer(r"\(\s*[A-Za-z_0-9]*\s*((?::\s*`?[A-Za-z_][A-Za-z0-9_]*`?\s*)+)", q):
        labels.update(x.strip("` ") for x in m.group(1).split(":") if x.strip("` "))
    types: set[str] = set()
    for m in re.finditer(r"\[\s*[A-Za-z_0-9]*\s*:\s*([A-Za-z_|`!]+)", q):
        types.update(x.strip("`!") for x in m.group(1).split("|") if x.strip("`!"))
    return labels, types


def main(argv: list[str]) -> int:
    try:
        onto = Ontology.load().validate()
    except OntologyError as e:
        print(f"INVALID {DOC_PATH.relative_to(ROOT)}")
        for prob in e.problems:
            print("  -", prob)
        return 1
    stmts = onto.statements()
    if "--ddl" in argv:
        for s in stmts:
            print(s.cypher + ";")
        return 0
    print(
        f"OK {DOC_PATH.relative_to(ROOT)} v{onto.doc['version']} (schema {onto.doc['schema'].split('/')[-2]}): "
        f"{len(onto.nodes)} nodes, {len(onto.relationships)} relationships, {len(onto.tables)} tables, "
        f"{len(onto.mappings())} seed mappings, {len(onto.all_tools())} tools, "
        f"{sum(s.kind == 'constraint' for s in stmts)} constraints, {sum(s.kind == 'index' for s in stmts)} indexes"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
