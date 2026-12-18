"""Ontology bundles: the domain extensions further reference scenarios load beside the core contract (README
"Scenario catalog"; docs/adr/006).

A bundle is a Neo4j Ontology Graph Spec document in contracts/ontology/bundles/<name>.yaml. It defines only the facts
the core contract lacks. Its relationships and mappings may end on core nodes (Party, Security, Document and the rest);
it may not redefine them. A bundle is always used composed with the core: core + bundle validates as one document,
compiles to one set of constraints and runs its canonical tools with the same parameter checks as graph.tools.

Rules beyond the composed document's own validation (checked by `python -m graph.bundles --check`):
- node ids, labels, relationship ids, table ids, mapping ids and tool ids are new: not in the core, not in another bundle
- a relationship type may be reused (from the core, within or across bundles) only with identical properties: Neo4j
  constraints apply per type
- every bundle node carries the record envelope and is keyed (tenant, id), like the core
- a bundle's seed mappings write only its own tables

Bundle data is loaded into its own run (s-<bundle>) by jobs/scenarios; ids carry a bundle prefix so KEY constraints
never collide with demo42.

Usage: python -m graph.bundles --check | --list | --ddl <bundle>
"""

from __future__ import annotations

import copy
import sys
from functools import cache
from pathlib import Path

import yaml

from graph.ontology import DOC_PATH, Ontology, OntologyError
from graph.tools import ToolError, _ok

ROOT = Path(__file__).resolve().parents[1]
BUNDLE_DIR = ROOT / "contracts/ontology/bundles"
ENVELOPE = {"tenant", "source", "sourceId", "version", "observedAt", "effectiveFrom", "effectiveTo", "run"}


def names() -> list[str]:
    return sorted(p.stem for p in BUNDLE_DIR.glob("*.yaml"))


def raw(bundle: str) -> dict:
    p = BUNDLE_DIR / f"{bundle}.yaml"
    if not p.is_file():
        raise KeyError(f"no bundle {bundle!r}; known: {names()}")
    return yaml.safe_load(p.read_text())


def compose(core: dict, ext: dict) -> dict:
    """core + bundle as one document. The bundle's seed mappings replace the core's (a bundle load writes only the
    bundle's tables); its tools, tables and indexes are added."""
    doc = copy.deepcopy(core)
    doc["id"] = f"{core['id']}+{ext['id']}"
    doc["version"] = f"{core['version']}+{ext['id']}.{ext['version']}"
    doc["nodes"].update(copy.deepcopy(ext.get("nodes", {})))
    doc["relationships"].update(copy.deepcopy(ext.get("relationships", {})))
    cx, ex = doc.setdefault("extensions", {}), ext.get("extensions", {})
    cx.setdefault("data_source_tables", {}).update(copy.deepcopy(ex.get("data_source_tables", {})))
    cx.setdefault("tools", {}).update(copy.deepcopy(ex.get("tools", {})))
    cx["data_source_mappings"] = {"seed": copy.deepcopy(ex.get("data_source_mappings", {}).get("seed", []))}
    return doc


@cache
def ontology(bundle: str) -> Ontology:
    """The composed, validated ontology of one bundle (core + bundle)."""
    core = yaml.safe_load(DOC_PATH.read_text())
    ext = raw(bundle)
    problems = own_rules(bundle, core, ext)
    onto = Ontology(compose(core, ext), BUNDLE_DIR / f"{bundle}.yaml")
    try:
        onto.validate()
    except OntologyError as e:
        problems += e.problems
    if problems:
        raise OntologyError([f"bundle {bundle}: {p}" for p in problems])
    return onto


def own_rules(bundle: str, core: dict, ext: dict) -> list[str]:
    p: list[str] = []
    if ext.get("id") != bundle:
        p.append(f"id {ext.get('id')!r} must equal the file name {bundle!r}")
    cx, ex = core.get("extensions", {}), ext.get("extensions", {})
    for kind, mine, theirs in (("node", ext.get("nodes", {}), core["nodes"]),
                               ("relationship", ext.get("relationships", {}), core["relationships"]),
                               ("table", ex.get("data_source_tables", {}), cx.get("data_source_tables", {})),
                               ("tool", ex.get("tools", {}), cx.get("tools", {}))):
        for k in mine:
            if k in theirs:
                p.append(f"{kind} {k} is already defined by the core contract")
    core_labels = {n.get("labels", {}).get("identifier") for n in core["nodes"].values()}
    core_types = {r["type"]: r for r in core["relationships"].values()}
    for nid, n in ext.get("nodes", {}).items():
        label = n.get("labels", {}).get("identifier")
        if label in core_labels:
            p.append(f"node {nid}: label {label} is a core label; reference the core node instead")
        props = set(n.get("properties", {}))
        if not ENVELOPE - {"effectiveTo"} <= props:
            p.append(f"node {nid}: missing envelope properties {sorted(ENVELOPE - {'effectiveTo'} - props)}")
        keys = [c["properties"] for c in n.get("constraints", {}).values() if c["type"] == "KEY"]
        if keys != [["tenant", "id"]]:
            p.append(f"node {nid}: must have exactly one KEY constraint on [tenant, id], got {keys}")
    for rid, r in ext.get("relationships", {}).items():
        props = set(r.get("properties", {}))
        if not ENVELOPE - {"effectiveTo"} <= props:
            p.append(f"relationship {rid}: missing envelope properties {sorted(ENVELOPE - {'effectiveTo'} - props)}")
        keys = [c["properties"] for c in r.get("constraints", {}).values() if c["type"] == "KEY"]
        if keys != [["tenant", "source", "sourceId", "version"]]:
            p.append(f"relationship {rid}: must have exactly one KEY on [tenant, source, sourceId, version], got {keys}")
        if r["type"] in core_types and _rel_shape(core_types[r["type"]]) != _rel_shape(r):
            p.append(f"relationship {rid}: type {r['type']} is a core type with different properties")
    tables = set(ex.get("data_source_tables", {}))
    for m in ex.get("data_source_mappings", {}).get("seed", []):
        if m["table"] not in tables:
            p.append(f"mapping {m.get('id')}: table {m['table']} is not one of this bundle's tables")
    if set(ex.get("data_source_mappings", {})) - {"seed"}:
        p.append("only the seed mapping list is supported in a bundle")
    return p


def _rel_shape(r: dict) -> tuple:
    """Constraints and property types are per relationship TYPE in Neo4j, so every definition of one type (in the core,
    in this bundle, in other bundles) must declare the same properties; endpoints may differ."""
    return tuple(sorted((k, v.get("type"), bool(v.get("must_exist"))) for k, v in r.get("properties", {}).items()))


def cross_bundle_problems() -> list[str]:
    """Labels, ids and constraint names are global in one database: no two bundles may define the same one."""
    p: list[str] = []
    seen: dict[tuple[str, str], str] = {}
    types: dict[str, tuple[str, tuple]] = {}  # type -> (first bundle, property shape)
    for b in names():
        ext = raw(b)
        ex = ext.get("extensions", {})
        items = [("node", k) for k in ext.get("nodes", {})]
        items += [("label", n.get("labels", {}).get("identifier")) for n in ext.get("nodes", {}).values()]
        items += [("relationship", k) for k in ext.get("relationships", {})]
        items += [("table", k) for k in ex.get("data_source_tables", {})]
        items += [("tool", k) for k in ex.get("tools", {})]
        items += [("mapping", m.get("id")) for m in ex.get("data_source_mappings", {}).get("seed", [])]
        for n in ext.get("nodes", {}).values():
            items += [("constraint", c.get("name")) for c in n.get("constraints", {}).values() if c.get("name")]
            items += [("index", i.get("name")) for i in n.get("extensions", {}).get("indexes", {}).values()
                      if i.get("name")]
        for item in items:
            if item in seen and seen[item] != b:
                p.append(f"{item[0]} {item[1]} is defined by bundles {seen[item]} and {b}")
            seen.setdefault(item, b)
        for r in ext.get("relationships", {}).values():
            shape = _rel_shape(r)
            if r["type"] in types and types[r["type"]][1] != shape:
                p.append(f"relationship type {r['type']} has different definitions in {types[r['type']][0]} and {b}")
            types.setdefault(r["type"], (b, shape))
    return p


def tool(bundle: str, tool_id: str, params: dict) -> dict:
    t = ontology(bundle).all_tools().get(tool_id)  # the bundle's tools and the core's
    if t is None:
        raise ToolError(f"unknown tool {tool_id!r} in bundle {bundle}")
    declared = t.get("parameters", {})
    if set(params) != set(declared):
        raise ToolError(f"tool {tool_id}: parameters {sorted(params)} != declared {sorted(declared)}")
    for name, spec in declared.items():
        if not _ok(params[name], spec["type"]):
            raise ToolError(f"tool {tool_id}: parameter {name} must be {spec['type']}, got {type(params[name]).__name__}")
    return t


def run_tool(session, bundle: str, tool_id: str, **params) -> list[dict]:
    """graph.tools.run_tool for a bundle's (or the core's) canonical tools."""
    t = tool(bundle, tool_id, params)
    if t["type"] == "CANONICAL_WRITE_QUERY":
        return session.execute_write(lambda tx: tx.run(t["query"], params).data())
    return session.execute_read(lambda tx: tx.run(t["query"], params).data())


def statements(bundle: str):
    """Constraint and index DDL for the bundle's own nodes and relationship types (the core's are graph.migrate's)."""
    onto = ontology(bundle)
    core_names = {s.name for s in Ontology.load().statements()}
    return [s for s in onto.statements() if s.name not in core_names]


def migrate(bundle: str) -> dict:
    """Constraints and indexes for the bundle in the scenario database: the core's and the bundle's (bundle "core"
    gives the core's only). The database that holds the reference run is never touched."""
    from graph.connection import SCENARIO_DATABASE, driver, ensure_database

    ensure_database(SCENARIO_DATABASE)
    wanted = Ontology.load().statements() if bundle == "core" else ontology(bundle).statements()
    drv, db = driver(write=True, database=SCENARIO_DATABASE)
    with drv:
        have = {r["name"] for r in drv.execute_query("SHOW CONSTRAINTS YIELD name", database_=db).records}
        have |= {r["name"] for r in drv.execute_query("SHOW INDEXES YIELD name", database_=db).records}
        created = 0
        for s in wanted:
            if s.name not in have:
                drv.execute_query(s.cypher, database_=db)
                created += 1
        drv.execute_query("CALL db.awaitIndexes(300)", database_=db)
    return {"bundle": bundle, "wanted": len(wanted), "created": created}


def check() -> list[str]:
    problems = cross_bundle_problems()
    for b in names():
        try:
            ontology(b)
        except (OntologyError, KeyError) as e:
            problems += e.problems if isinstance(e, OntologyError) else [str(e)]
    return problems


def main(argv: list[str]) -> int:
    if "--list" in argv:
        for b in names():
            o = ontology(b)
            ext = raw(b)
            print(f"{b:<12} v{ext['version']}: {len(ext.get('nodes', {}))} nodes, "
                  f"{len(ext.get('relationships', {}))} relationships, "
                  f"{len(ext.get('extensions', {}).get('tools', {}))} tools, {len(statements(b))} statements "
                  f"(composed {len(o.nodes)} nodes)")
        return 0
    if "--ddl" in argv:
        for s in statements(argv[argv.index("--ddl") + 1]):
            print(s.cypher + ";")
        return 0
    problems = check()
    for x in problems:
        print("  -", x)
    print(f"bundles: {'INVALID' if problems else 'OK'} {len(names())} bundles ({', '.join(names())})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
