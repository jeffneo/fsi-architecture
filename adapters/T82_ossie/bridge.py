"""T82 bridge: Apache Ossie documents -> Neo4j Ontology Graph Specification documents, and back (README architecture G).

Ossie is the authored source (docs/adr/000); the graph documents are generated, never edited:

  graph/generated/ontology/cf-control.v<N>.yaml   one OGS 3.0.0 document per version: labels, relationship types,
                                                  KEY constraints, data source mappings from the Ossie mapping and
                                                  the canonical group_exposure query with that version's control rule
  graph/generated/definitions.json               what the gateway serves GET /ontology/diff from: per version the
                                                  concepts, constraints, canonical queries, Ossie metrics, the rule,
                                                  the content hash the graph records as loaded, and every lossy step

Translation (driven by neo4j:* annotations in the Ossie ontology):
- an EntityType with neo4j:node becomes a node; its label is neo4j:label; identify_by becomes the KEY (tenant first,
  or neo4j:key for versioned records); iri becomes the node's reference.
- a relationship with one value-type role and neo4j:property becomes a node property, typed from the value type's
  built-in base; a unary relationship becomes a BOOLEAN property.
- a relationship with one entity role and neo4j:type becomes a relationship type with the record-envelope KEY.
- Party.controls becomes the control predicate (rules.py); the other derived relationships are implemented by the
  canonical query and listed as exclusions, as are verbalizations, value-type requires and multiplicities.
- object and link mappings become OGS node and relationship mappings over the semantic model's datasets.

The main contract (contracts/ontology/connected-finance.yaml) is hand-maintained; tests hold it in step with every
generated document (same labels, types, keys and property types) and require its group_exposure tool to be the
template rendered with rules.dispatch, so the two cannot drift.

Usage: python -m adapters.T82_ossie.bridge --write | --check | --show <version>
"""

from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

import yaml

from adapters.T82_ossie import documents, rules
from adapters.T82_ossie.documents import ONTOLOGY_ID, ROOT, Version

GEN = ROOT / "graph/generated"
ONTO_DIR = GEN / "ontology"
DEFINITIONS = GEN / "definitions.json"
G_FIXTURE = ROOT / "seed/fixtures/g-ontology/versions.json"
SCHEMA = "https://neo4j.com/docs/ontology-graph-spec/3.0.0/schema.json"
BUILTIN = {"String": "STRING", "Integer": "INTEGER", "Decimal": "FLOAT", "Float": "FLOAT", "Boolean": "BOOLEAN",
           "Date": "DATE", "DateTime": "ZONED DATETIME"}
COLUMN_TYPES = {"String": "text", "Integer": "bigint", "Boolean": "boolean", "Date": "date", "DateTime": "timestamptz"}
ENVELOPE = {
    "tenant": {"type": "STRING", "must_exist": True},
    "source": {"type": "STRING"},
    "sourceId": {"type": "STRING"},
    "version": {"type": "INTEGER"},
    "observedAt": {"type": "ZONED DATETIME"},
    "effectiveFrom": {"type": "ZONED DATETIME"},
    "effectiveTo": {"type": "ZONED DATETIME"},
    "run": {"type": "STRING"},
}
REL_KEY = ["tenant", "source", "sourceId", "version"]
MAX_HOPS = 6

# ---------- the canonical group exposure query ----------
# {control:a} and {control:u} are the control predicate on one OwnershipAssertion. The query is the architecture C
# assignment reduced to one group per position: walk current control hops upward from the issuer, at most 6, to the
# parties nobody controls (tops). Exactly one top is the position's group; none (circular, truncated, missing issuer)
# or several (conflict) leave the group null, and the value stays in totalMinor.
_CURRENT = ("{v}.tenant = $tenant AND {v}.observedAt <= datetime($asOf) AND {v}.effectiveFrom <= datetime($asOf)\n"
            "{i}AND ({v}.effectiveTo IS NULL OR {v}.effectiveTo > datetime($asOf))\n"
            "{i}AND NOT EXISTS {{ (n:OwnershipAssertion)-[:SUPERSEDES]->({v}) WHERE n.observedAt <= datetime($asOf) }}")
GROUP_EXPOSURE = """{head}MATCH (:Snapshot {{tenant: $tenant, id: $snapshotId}})<-[:IN_SNAPSHOT]-(pos:Position)<-[:HAS]-(:Portfolio {{tenant: $tenant, id: $portfolioId}})
WHERE pos.marketValueMinor IS NOT NULL
MATCH (pos)-[:IN]->(sec:Security {{tenant: $tenant}})
OPTIONAL MATCH (sec)-[:ISSUED_BY]->(iss:Party {{tenant: $tenant}})
CALL ({imports}) {{
  OPTIONAL MATCH (iss) ((x:Party)<-[:OWNED]-(a:OwnershipAssertion)-[:OWNER]->(y:Party)
    WHERE {control_a} AND {current_a}){{0,{hops}}} (top:Party)
  WITH DISTINCT top
  WHERE top IS NOT NULL AND NOT EXISTS {{
    MATCH (top)<-[:OWNED]-(u:OwnershipAssertion)-[:OWNER]->(:Party)
    WHERE {control_u} AND {current_u} }}
  RETURN collect(top.id) AS tops
}}
WITH pos, CASE WHEN size(tops) = 1 THEN tops[0] END AS groupId
WITH collect({{groupId: groupId, valueMinor: pos.marketValueMinor, positionId: pos.id, currency: pos.currency}}) AS rows
UNWIND rows AS r
WITH rows, r.groupId AS groupId, sum(r.valueMinor) AS groupMinor, collect(r.positionId) AS positionIds
RETURN groupId, groupMinor, positionIds, reduce(s = 0, x IN rows | s + x.valueMinor) AS totalMinor,
       reduce(s = [], x IN rows | CASE WHEN x.currency IN s THEN s ELSE s + x.currency END) AS currencies
ORDER BY groupMinor DESC, groupId"""
GROUP_EXPOSURE_PARAMS = {
    "tenant": {"type": "STRING", "description": "Tenant from authenticated context."},
    "portfolioId": {"type": "STRING", "description": "Portfolio."},
    "snapshotId": {"type": "STRING", "description": "Holdings snapshot, from exposure_snapshot."},
    "asOf": {"type": "STRING", "description": "ISO 8601 UTC cutoff for which ownership assertions are current."},
}
DEFINITION_PARAM = {"definitionId": {"type": "STRING",
                                     "description": "Loaded business definition, e.g. cf-control@1 (architecture G)."}}


def group_exposure_query(rule: rules.Rule | None) -> str:
    """The template with one version's literal predicate, or (rule None) the main contract's dispatch predicate."""
    indent = "      "
    if rule is None:
        head = "MATCH (ov:OntologyVersion {tenant: $tenant, id: $definitionId})\n"
        ca, cu, imports = rules.dispatch("a"), rules.dispatch("u"), "iss, ov"
    else:
        head, ca, cu, imports = "", rule.cypher("a"), rule.cypher("u"), "iss"
    return GROUP_EXPOSURE.format(head=head, imports=imports, control_a=ca, control_u=cu, hops=MAX_HOPS,
                                 current_a=_CURRENT.format(v="a", i=indent), current_u=_CURRENT.format(v="u", i=indent))


def group_exposure_tool(rule: rules.Rule | None) -> dict:
    which = ("the control rule of the OntologyVersion named by definitionId" if rule is None else
             f"control as {rule.summary} (rule {rule.rule})")
    return {
        "type": "CANONICAL_READ_QUERY",
        "name": "Group exposure of a portfolio under a definition of control (architecture G)",
        "description": "Generated by the T82 bridge from the Ossie ontology (Party.controls, ultimately_controls, "
                       f"in_group_of): {which}. One row per group head with the value assigned to it and the "
                       "portfolio total; a null groupId carries the unresolved value (conflict, circular, truncated, "
                       "missing issuer), which stays in the denominator.",
        "query": group_exposure_query(rule),
        "parameters": dict(GROUP_EXPOSURE_PARAMS, **(DEFINITION_PARAM if rule is None else {})),
    }


def issuer_group_view(rule: rules.Rule, name: str) -> str:
    """Party.in_group_of as a recursive PostgreSQL view over the staged ownership and positions (metric.py): the
    SQL twin of group_exposure, so the metric is computed outside Neo4j from the same Ossie rule."""
    return f"""CREATE VIEW g_semantic.{name} AS
WITH RECURSIVE ctl AS (
  SELECT owner_id, owned_id FROM g_semantic.ownership_asof WHERE {rule.sql()}
), parties AS (
  SELECT issuer_id AS party_id FROM g_semantic.positions WHERE issuer_id IS NOT NULL
  UNION SELECT owner_id FROM g_semantic.ownership_asof
  UNION SELECT owned_id FROM g_semantic.ownership_asof
), up (issuer_id, party_id, depth, path) AS (
  SELECT party_id, party_id, 0, ARRAY[party_id] FROM parties
  UNION ALL
  SELECT up.issuer_id, c.owner_id, up.depth + 1, up.path || c.owner_id
  FROM up JOIN ctl c ON c.owned_id = up.party_id
  WHERE up.depth < {MAX_HOPS} AND NOT c.owner_id = ANY (up.path)
), tops AS (
  SELECT DISTINCT up.issuer_id, up.party_id AS top_id FROM up
  WHERE NOT EXISTS (SELECT 1 FROM ctl c WHERE c.owned_id = up.party_id)
)
SELECT issuer_id, min(top_id) AS group_id FROM tops GROUP BY issuer_id HAVING count(*) = 1"""


# ---------- Ossie -> OGS ----------
def _base_type(v: Version, concept: str) -> str:
    seen = set()
    while concept not in BUILTIN:
        if concept in seen:
            raise ValueError(f"value type cycle at {concept}")
        seen.add(concept)
        c = v.concept(concept)
        if c["type"] != "ValueType":
            raise ValueError(f"{concept} is not a value type")
        concept = c["extends"][0]
    return BUILTIN[concept]


def _entities(v: Version) -> dict[str, dict]:
    return {c["concept"]: c for c in v.ontology["ontology"] if c["type"] == "EntityType"}


def _node_id(v: Version, concept: str) -> str:
    return _entities(v)[concept]["annotations"]["neo4j:node"]


def _props(v: Version, c: dict) -> dict[str, tuple[str, str]]:
    """neo4j property -> (Ossie relationship, Neo4j type)."""
    out = {}
    for r in c.get("relationships", []):
        prop = r.get("annotations", {}).get("neo4j:property")
        if prop is None:
            continue
        roles = r.get("roles", [])
        out[prop] = (r["name"], "BOOLEAN" if not roles else _base_type(v, roles[0]["concept"]))
    return out


def _key(c: dict, props: dict) -> list[str]:
    ann = c.get("annotations", {})
    if "neo4j:key" in ann:
        return list(ann["neo4j:key"])
    by_rel = {rel: p for p, (rel, _) in props.items()}
    return ["tenant"] + [by_rel[r] for r in c["identify_by"]]


def to_t81(v: Version) -> tuple[dict, list[dict]]:
    """One OGS document for this version, and the lossy steps as exclusions."""
    rule = rules.from_version(v)
    excl: list[dict] = []
    nodes, rels, rel_index = {}, {}, {}
    entities = _entities(v)
    for name, c in entities.items():
        ann = c.get("annotations", {})
        if "neo4j:node" not in ann:
            excl.append({"element": name, "reason": "entity type without neo4j:node is not projected"})
            continue
        nid = ann["neo4j:node"]
        props = _props(v, c)
        key = _key(c, props)
        node = {"labels": {"identifier": ann.get("neo4j:label", name),
                           **({"implied": list(ann["neo4j:implied"])} if "neo4j:implied" in ann else {})}}
        if c.get("description"):
            node["description"] = c["description"]
        node["properties"] = copy.deepcopy(ENVELOPE)
        for p, (_, t) in props.items():
            node["properties"][p] = {"type": t, **({"must_exist": True} if p in key else {})}
        for p in key:
            node["properties"].setdefault(p, {})["must_exist"] = True
        node["constraints"] = {f"{nid}_key": {"type": "KEY", "properties": key, "name": f"{nid}_key"}}
        if c.get("iri"):
            node["reference"] = c["iri"]
        nodes[nid] = node
        for r in c.get("relationships", []):
            rann = r.get("annotations", {})
            q = f"{name}.{r['name']}"
            if "neo4j:type" in rann:
                rid, typ = rann["neo4j:relationship"], rann["neo4j:type"]
                target = r["roles"][0]["concept"]
                rels[rid] = {"type": typ, "from": {"node": nid}, "to": {"node": _node_id(v, target)},
                             "properties": copy.deepcopy(ENVELOPE),
                             "constraints": {f"{rid}_key": {"type": "KEY", "properties": list(REL_KEY),
                                                            "name": f"rel_{typ.lower()}_key"}}}
                for p in REL_KEY:
                    rels[rid]["properties"][p] = {**ENVELOPE[p], "must_exist": True}
                rel_index[(name, r["name"])] = rid
                if r.get("multiplicity"):
                    excl.append({"element": q, "reason": f"multiplicity {r['multiplicity']} is not a graph "
                                                         "constraint; documented, not enforced"})
            elif "neo4j:property" not in rann and not r.get("derived_by"):
                excl.append({"element": q, "reason": "relationship has no neo4j annotation and is not projected"})
            if r.get("derived_by") and q != "Party.controls":
                excl.append({"element": q, "reason": "derived_by is implemented by the canonical query "
                                                     "group_exposure, not translated expression by expression"})
    for c in v.ontology["ontology"]:
        if c["type"] == "ValueType" and c.get("requires"):
            excl.append({"element": c["concept"], "reason": f"requires {c['requires']} is not a graph constraint"})
    excl.append({"element": "verbalizes", "reason": "verbalization patterns have no place in the graph document"})
    tables, mappings, mexcl = _mappings(v, nodes, rels, rel_index)
    excl += mexcl
    ann = v.annotations
    doc = {
        "schema": SCHEMA,
        "version": f"{v.version}.0.0",
        "id": ONTOLOGY_ID,
        "name": f"{ONTOLOGY_ID} version {v.version} ({ann['cf:status']})",
        "description": f"Generated by the T82 bridge from Ossie ontology {v.ontology['name']}, semantic model "
                       f"{v.semantic_model['name']} and mapping {v.mapping['name']} ({v.content_hash}). "
                       f"Control: {rule.summary}. Do not edit.",
        "nodes": nodes,
        "relationships": rels,
        "extensions": {
            "data_source_tables": tables,
            "data_source_mappings": {"ossie": mappings},
            "tools": {"group_exposure": group_exposure_tool(rule)},
        },
    }
    return doc, excl


def _field_of(expr: str) -> tuple[str, str, str | None]:
    """'ds.field' or 'ds.field WHERE ( ds.flag = TRUE )' -> (dataset, field, flag)."""
    m = re.fullmatch(r"(\w+)\.(\w+)(?: WHERE \( \1\.(\w+) = TRUE \))?", expr.strip())
    if not m:
        raise ValueError(f"unsupported mapping expression {expr!r}")
    return m.group(1), m.group(2), m.group(3)


def _mappings(v: Version, nodes: dict, rels: dict, rel_index: dict) -> tuple[dict, list, list]:
    tables = {}
    for d in v.semantic_model["datasets"]:
        tables[d["name"]] = {
            "source": f"postgresql:{d['source']}",
            "columns": [{"name": f["name"], "type": COLUMN_TYPES[f["datatype"]], "nullable": f["name"] not in
                         d.get("primary_key", [])} for f in d["fields"]],
            "primary_keys": list(d.get("primary_key", [])),
        }
    entities = _entities(v)
    out, excl = [], []

    def referents(concept: str, om: dict) -> dict[str, tuple[str, str]]:
        """identifying property -> (dataset, field) for one object mapping of an entity."""
        props = {rel: p for p, (rel, _) in _props(v, entities[concept]).items()}
        res = {}
        for rm in om.get("referent_mappings", []):
            ds, fld, _ = _field_of(rm["expression"])
            res[props[rm["relationship"]]] = (ds, fld)
        return res

    def envelope_cols(ds: str) -> dict[str, str]:
        fields = {f["name"] for f in v.dataset(ds)["fields"]}
        pk = v.dataset(ds)["primary_key"][0]
        return {"tenant": "tenant", "source": "source", "sourceId": "source_id" if "source_id" in fields else pk,
                "version": "record_version"}

    def node_mapping(concept: str, om: dict, extra: dict[str, str], mid: str) -> dict | None:
        nid = _node_id(v, concept)
        refs = referents(concept, om)
        dss = {ds for ds, _ in refs.values()}
        if len(dss) != 1:
            excl.append({"element": f"{concept} mapping", "reason": "identifier spans datasets; not generated"})
            return None
        ds = dss.pop()
        key = nodes[nid]["constraints"][f"{nid}_key"]["properties"]
        props = {"tenant": {"column": "tenant"}}
        env = envelope_cols(ds)
        for p in key:
            if p in refs:
                props[p] = {"column": refs[p][1]}
            elif p in env:
                props[p] = {"column": env[p]}
        for p, (_, col) in refs.items():
            props.setdefault(p, {"column": col})
        for p, col in extra.items():
            props[p] = {"column": col}
        return {"type": "NODE", "id": mid, "node": nid, "table": ds, "mode": "MERGE",
                "identifying_properties": list(key), "properties": props}

    for cm in v.mapping["concept_mappings"]:
        concept = cm["concept"]
        nid = _node_id(v, concept)
        for i, om in enumerate(cm.get("object_mappings", [])):
            ds, fld = next(iter(referents(concept, om).values()))
            m = node_mapping(concept, om, {}, f"ossie_{nid}_{ds}_{fld}")
            if m:
                out.append(m)
        props_by_rel = {rel: p for p, (rel, _) in _props(v, entities[concept]).items()}
        for lm in cm.get("link_mappings", []):
            own = lm["object_mapping"]
            if lm.get("relationship"):  # a level-1 unary flag on its own tree
                rel = lm["relationship"]
                ds, fld, flag = _field_of(own["referent_mappings"][0]["expression"])
                m = node_mapping(concept, {"referent_mappings": [
                    {**rm, "expression": rm["expression"].split(" WHERE ")[0]} for rm in own["referent_mappings"]]},
                    {props_by_rel[rel]: flag}, f"ossie_{nid}_{rel}")
                if m:
                    out.append(m)
                continue
            values = {}
            for ch in lm.get("children", []):
                rel, om = ch["relationship"], ch["object_mapping"]
                if rel in props_by_rel:
                    values[props_by_rel[rel]] = _field_of(om["expression"])[1]
                    continue
                rid = rel_index.get((concept, rel))
                if rid is None:
                    excl.append({"element": f"{concept}.{rel}", "reason": "mapped link has no graph projection"})
                    continue
                src = referents(concept, own)
                dst = referents(om["concept"], om)
                ds = {d for d, _ in [*src.values(), *dst.values()]}
                used = {f for _, f in [*src.values(), *dst.values()]}
                if len(ds) != 1 or not set(v.dataset(next(iter(ds)))["primary_key"]) <= used:
                    excl.append({"element": f"{concept}.{rel}", "reason": "no dataset row identifies the link "
                                 "(the dataset's primary key is not among its endpoints); mapped in the main "
                                 "contract from its own source table"})
                    continue
                ds = ds.pop()
                env = envelope_cols(ds)
                to_nid = _node_id(v, om["concept"])
                fk = nodes[nid]["constraints"][f"{nid}_key"]["properties"]
                tk = nodes[to_nid]["constraints"][f"{to_nid}_key"]["properties"]
                out.append({
                    "type": "RELATIONSHIP", "id": f"ossie_{rid}", "relationship": rid, "table": ds, "mode": "MERGE",
                    "identifying_properties": list(REL_KEY),
                    "from_node_identifier": [{"node_property": p, "relationship_column":
                                              src[p][1] if p in src else env[p]} for p in fk],
                    "to_node_identifier": [{"node_property": p, "relationship_column":
                                            dst[p][1] if p in dst else env[p]} for p in tk],
                    "properties": {p: {"column": env[p]} for p in REL_KEY},
                })
            if values:
                m = node_mapping(concept, own, values, f"ossie_{nid}_values")
                if m:
                    out.append(m)
    seen, uniq = set(), []
    for m in out:
        if m["id"] not in seen:
            seen.add(m["id"])
            uniq.append(m)
    return tables, uniq, excl


# ---------- OGS -> Ossie (round trip) ----------
def projection(v: Version) -> dict:
    """The part of an Ossie version the graph document carries: entities with their identifiers and projected
    relationships, and the control rule. from_t81 must reproduce exactly this."""
    out = {}
    for name, c in _entities(v).items():
        props = _props(v, c)
        links = {}
        for r in c.get("relationships", []):
            t = r.get("annotations", {}).get("neo4j:type")
            if t:
                links[t] = r["roles"][0]["concept"]
        out[name] = {"label": c["annotations"].get("neo4j:label", name), "key": _key(c, props),
                     "properties": {p: t for p, (_, t) in props.items()}, "links": links}
    return {"entities": out, "control": rules.from_version(v).expression}


def from_t81(doc: dict) -> dict:
    """Read a generated graph document back into the same shape as projection()."""
    label = {nid: n["labels"]["identifier"] for nid, n in doc["nodes"].items()}
    out = {}
    for nid, n in doc["nodes"].items():
        key = next(iter(n["constraints"].values()))["properties"]
        # the envelope is implicit, except a key part the Ossie identifier names (an assertion's version)
        named = [p for p in key if p not in ("tenant", "source", "sourceId")]
        props = {p: d["type"] for p, d in n["properties"].items() if p not in ENVELOPE or p in named}
        links = {r["type"]: label[r["to"]["node"]] for r in doc["relationships"].values() if r["from"]["node"] == nid}
        out[label[nid]] = {"label": label[nid], "key": key, "properties": props, "links": links}
    q = doc["extensions"]["tools"]["group_exposure"]["query"]
    m = re.search(r"WHERE (.+?) AND a\.tenant = \$tenant", q)
    return {"entities": out, "control": rules.from_cypher(m.group(1), "a").expression}


# ---------- definitions.json for the gateway ----------
def concepts(v: Version) -> dict[str, dict]:
    """Every concept and relationship, keyed Concept or Concept.relationship, as comparable JSON."""
    out = {}
    for c in v.ontology["ontology"]:
        out[c["concept"]] = {k: c[k] for k in sorted(c) if k not in ("relationships", "concept")}
        for r in c.get("relationships", []):
            out[f"{c['concept']}.{r['name']}"] = {k: r[k] for k in sorted(r) if k != "name"}
    return out


def metrics(v: Version) -> dict[str, dict]:
    """Each Ossie metric with the datasets and fields it depends on, so a definition change that leaves a metric's own
    expression alone still shows up as a changed input. A joined dataset is an input only when the metric is queried
    by one of its fields (the description names the MetricFlow dimension, e.g. issuer_id__group_id): Ossie metrics
    carry no group-by of their own."""
    sm = v.semantic_model
    out = {}
    for m in sm.get("metrics", []):
        used = sorted(set(re.findall(r"(\w+)\.\w+", m["expression"]["sql"])))
        joined = sorted({r["to"] for r in sm.get("relationships", []) if r["from"] in used
                         and any(f"{r['from_columns'][0]}__{f['name']}" in m.get("description", "")
                                 for f in v.dataset(r["to"])["fields"])})
        deps = {}
        for ds in used + joined:
            d = v.dataset(ds)
            deps[ds] = {"source": d["source"], "fields": {f["name"]: f["expression"]["sql"] for f in d["fields"]}}
        out[m["name"]] = {"expression": m["expression"]["sql"], "datatype": m.get("datatype"), "inputs": deps}
    out["ownership.controls"] = {"expression": v.field("ownership", "controls")["expression"]["sql"],
                                 "datatype": "Boolean", "inputs": {}}
    return out


def definition(v: Version) -> dict:
    doc, excl = to_t81(v)
    rule = rules.from_version(v)
    ann = v.annotations
    constraints = {}
    for kind in ("nodes", "relationships"):
        for oid, o in doc[kind].items():
            for c in o["constraints"].values():
                constraints[c["name"]] = {"on": f"{kind[:-1]}:{oid}", "type": c["type"], "properties": c["properties"]}
    semantic_excl = [{"element": f"semantic model {v.semantic_model['name']}" + (f" dataset {d['name']}"
                      if d else ""), "reason": f"nonportable {e['vendor_name']} extension {sorted(e['data'])} is "
                      "carried for MetricFlow, not portable Ossie"}
                     for d, e in [(None, e) for e in v.semantic_model.get("nonportable_extensions", [])]
                     + [(d, e) for d in v.semantic_model["datasets"] for e in d.get("nonportable_extensions", [])]]
    return {
        "definitionId": v.definition_id,
        "ontologyId": ONTOLOGY_ID,
        "version": v.version,
        "status": ann["cf:status"],
        "approvedBy": ann.get("cf:approvedBy"),
        "proposedBy": ann.get("cf:proposedBy"),
        "summary": ann["cf:summary"],
        "controlRule": rule.rule,
        "thresholdBps": rule.threshold_bps,
        "controlExpression": rule.expression,
        "contentHash": v.content_hash,
        "documents": {k: str(documents.path(v.version, k).relative_to(ROOT)) for k in documents.KINDS},
        "names": {k: getattr(v, k)["name"] for k in documents.KINDS},
        "concepts": concepts(v),
        "constraints": constraints,
        "canonicalQueries": {t: q["query"] for t, q in doc["extensions"]["tools"].items()},
        "metrics": metrics(v),
        "exclusions": excl + semantic_excl,
    }


def fixture_versions() -> dict[str, dict]:
    fx = json.loads(G_FIXTURE.read_text())
    return {v["ontologyVersion"]: v for v in fx["versions"]}


def definitions_doc() -> dict:
    vs = documents.all_versions()
    fx = json.loads(G_FIXTURE.read_text())
    return {"_comment": "Generated by `python -m adapters.T82_ossie.bridge --write` from contracts/ossie. Do not edit.",
            "ontologyId": ONTOLOGY_ID, "pin": documents.PIN, "probes": fx["probes"],
            "versions": {ver: definition(v) for ver, v in vs.items()}}


def files() -> dict[Path, str]:
    out = {DEFINITIONS: json.dumps(definitions_doc(), indent=2, sort_keys=False) + "\n"}
    for ver, v in documents.all_versions().items():
        doc, _ = to_t81(v)
        out[ONTO_DIR / f"cf-control.v{ver}.yaml"] = (
            "# Generated by the T82 bridge (adapters/T82_ossie/bridge.py) from contracts/ossie. Do not edit.\n"
            + yaml.safe_dump(doc, sort_keys=False, width=120, allow_unicode=True))
    return out


def main(argv: list[str]) -> int:
    if "--write" in argv:
        ONTO_DIR.mkdir(parents=True, exist_ok=True)
        for p, data in files().items():
            p.write_text(data)
            print(f"bridge: wrote {p.relative_to(ROOT)}")
        return 0
    if "--check" in argv:
        stale = [p for p, data in files().items() if not p.exists() or p.read_text() != data]
        for p in stale:
            print(f"bridge: {p.relative_to(ROOT)} is stale; run `make contracts`")
        if not stale:
            print("bridge: generated graph documents and definitions in sync with contracts/ossie")
        return 1 if stale else 0
    if "--show" in argv:
        v = documents.all_versions()[argv[argv.index("--show") + 1]]
        print(yaml.safe_dump(to_t81(v)[0], sort_keys=False, width=120))
        return 0
    print("usage: python -m adapters.T82_ossie.bridge --write | --check | --show <version>")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
