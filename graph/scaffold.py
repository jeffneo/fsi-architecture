"""Render a bundle ontology document (contracts/ontology/bundles/<name>.yaml) from a compact spec.

A convenience for writing bundles consistently: every node gets the record envelope, a KEY on (tenant, id), a run
index, a source table and a seed mapping; every relationship gets the envelope, a KEY on (tenant, source, sourceId,
version), a source table with the endpoint id columns and a seed mapping. The rendered YAML is the source of truth
afterwards (graph/bundles.py validates it); edit it by hand or re-render from your spec.

    from graph.scaffold import render, N, R
    doc = render("operations", "0.1.0", "Operations and resilience bundle",
                 nodes={"Host": N("A server", hostname=("STRING", True), os="STRING")},
                 rels={"RUNS_ON": R("Application", "Host", "The application runs on the host")},
                 tools={...})                      # canonical tools, written in full (type, description, parameters, query)
    Path("contracts/ontology/bundles/operations.yaml").write_text(dump(doc))

A relationship endpoint may be a core label (Party, Security, Document, ...): it is referenced, never redefined.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import yaml

from graph.ontology import Ontology

SCHEMA = "https://neo4j.com/docs/ontology-graph-spec/3.0.0/schema.json"
ENV_NODE = {"tenant": ("STRING", True), "source": ("STRING", True), "sourceId": ("STRING", True),
            "version": ("INTEGER", True), "observedAt": ("ZONED DATETIME", True),
            "effectiveFrom": ("ZONED DATETIME", True), "effectiveTo": ("ZONED DATETIME", False),
            "run": ("STRING", True)}


@dataclass
class N:
    """A node: description, then property=type or property=(type, required) or property=(type, required, one_of)."""
    description: str
    props: dict = field(default_factory=dict)
    reference: str | None = None

    def __init__(self, description: str, reference: str | None = None, **props):
        self.description, self.reference, self.props = description, reference, props


@dataclass
class R:
    start: str
    end: str
    description: str
    props: dict = field(default_factory=dict)
    rid: str | None = None  # relationship id; default <type lower>_<start lower>_<end lower>

    def __init__(self, start: str, end: str, description: str, rid: str | None = None, **props):
        self.start, self.end, self.description, self.rid, self.props = start, end, description, rid, props


def snake(s: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", s).lower()


def _prop(spec) -> dict:
    if isinstance(spec, str):
        spec = (spec, False)
    t, req, *rest = spec
    out = {"type": t}
    if req:
        out["must_exist"] = True
    if rest and rest[0]:
        out["one_of"] = list(rest[0])
    return out


def _cols(names: list[str]) -> list[dict]:
    return [{"name": n, "type": "string", "nullable": n not in ("tenant", "run")} for n in names]


def render(name: str, version: str, description: str, nodes: dict[str, N], rels: dict[str, R | list[R]],
           tools: dict | None = None) -> dict:
    tools = {k: {"name": k, **v} for k, v in (tools or {}).items()}
    core = Ontology.load()
    core_ids = {core.label(nid): nid for nid in core.nodes}
    node_ids = {label: snake(label) for label in nodes}
    doc_nodes, doc_rels, tables, maps = {}, {}, {}, []
    for label, n in nodes.items():
        nid = node_ids[label]
        props = {k: _prop(v) for k, v in ENV_NODE.items()}
        props["id"] = {"type": "STRING", "description": f"{label} identifier, unique per tenant.", "must_exist": True}
        props["scope"] = {"type": "STRING", "description": "Restricted scope (a persona must hold it to see the node); "
                                                             "null means every persona of the bundle may see it."}
        props.update({k: _prop(v) for k, v in n.props.items()})
        body = {"labels": {"identifier": label}, "description": n.description, "properties": props,
                "constraints": {f"{nid}_key": {"type": "KEY", "properties": ["tenant", "id"], "name": f"{nid}_key"}},
                "extensions": {"indexes": {f"{nid}_run": {"type": "RANGE", "labels": [label], "properties": ["run"],
                                                          "name": f"{nid}_run"}}}}
        if n.reference:
            body["reference"] = n.reference
        doc_nodes[nid] = body
        table = f"{nid}s"
        tables[table] = {"source": f"seed/fixtures/bundles/{name} (prepared by jobs/scenarios/{name}.py)",
                         "columns": _cols(list(props))}
        maps.append({"type": "NODE", "id": f"map_{nid}", "node": nid, "table": table, "mode": "MERGE",
                     "identifying_properties": ["tenant", "id"],
                     "properties": {p: {"column": p} for p in props}})
    for rtype, rs in rels.items():
        for r in rs if isinstance(rs, list) else [rs]:
            ends = []
            for lab in (r.start, r.end):
                if lab in node_ids:
                    ends.append(node_ids[lab])
                elif lab in core_ids:
                    ends.append(core_ids[lab])
                else:
                    raise KeyError(f"{rtype}: endpoint {lab} is neither a bundle nor a core label")
            rid = r.rid or f"{rtype.lower()}_{ends[0]}_{ends[1]}"
            props = {k: _prop(v) for k, v in ENV_NODE.items()}
            props.update({k: _prop(v) for k, v in r.props.items()})
            doc_rels[rid] = {"type": rtype, "from": {"node": ends[0]}, "to": {"node": ends[1]},
                             "description": r.description, "properties": props,
                             "constraints": {f"{rid}_key": {"type": "KEY",
                                                            "properties": ["tenant", "source", "sourceId", "version"],
                                                            "name": f"rel_{rtype.lower()}_key"}}}
            table = f"rel_{rid}"
            tables[table] = {"source": f"seed/fixtures/bundles/{name} (prepared by jobs/scenarios/{name}.py)",
                             "columns": _cols(list(props) + ["fromId", "toId"])}
            maps.append({"type": "RELATIONSHIP", "id": f"map_{rid}", "relationship": rid, "table": table,
                         "mode": "MERGE", "identifying_properties": ["tenant", "source", "sourceId", "version"],
                         "from_node_identifier": [{"node_property": "tenant", "relationship_column": "tenant"},
                                                  {"node_property": "id", "relationship_column": "fromId"}],
                         "to_node_identifier": [{"node_property": "tenant", "relationship_column": "tenant"},
                                                {"node_property": "id", "relationship_column": "toId"}],
                         "properties": {p: {"column": p} for p in props}})
    return {"schema": SCHEMA, "version": version, "id": name, "name": f"Connected Finance bundle: {name}",
            "description": description, "nodes": doc_nodes, "relationships": doc_rels,
            "extensions": {"data_source_tables": tables, "tools": tools,
                           "data_source_mappings": {"seed": maps}}}


def dump(doc: dict) -> str:
    head = (f"# Bundle {doc['id']} (graph/bundles.py; docs/adr/006): the facts the core contract lacks for this bundle's\n"
            "# scenarios, composed with contracts/ontology/connected-finance.yaml. Validate: python -m graph.bundles\n")
    return head + yaml.safe_dump(doc, sort_keys=False, width=120, allow_unicode=True)
