"""Check an adapter's graph effect against its ontology document, and apply it to Neo4j under the adapter's run.

The check is the one the loader enforces for seed data: every label and relationship type is defined, nodes MERGE on
their KEY (tenant, id), relationships on (tenant, source, sourceId, version) between the right node types, every
property is declared with the declared type, required properties (the record envelope among them) are present, and
every record carries the adapter's synthetic run.
"""

from __future__ import annotations

from datetime import date, datetime
from functools import cache

from graph.ontology import Ontology


@cache
def ontology(name: str) -> Ontology:
    if name == "core":
        return Ontology.load().validate()
    from graph import bundles
    return bundles.ontology(name)


def _type_ok(v, t: str) -> bool:
    if t.startswith("LIST<"):
        return isinstance(v, list) and all(_type_ok(x, t[5:-1]) for x in v)
    if t == "STRING":
        return isinstance(v, str)
    if t == "INTEGER":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "FLOAT":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if t == "BOOLEAN":
        return isinstance(v, bool)
    if t == "ZONED DATETIME":
        try:
            return isinstance(v, str) and datetime.fromisoformat(v).tzinfo is not None
        except ValueError:
            return False
    if t == "DATE":
        try:
            return isinstance(v, str) and date.fromisoformat(v) is not None
        except ValueError:
            return False
    return False


def _props_problems(where: str, values: dict, defs: dict, run: str) -> list[str]:
    p = []
    for k, v in values.items():
        if k not in defs:
            p.append(f"{where}: property {k} is not declared")
        elif v is not None and not _type_ok(v, defs[k].get("type", "STRING")):
            p.append(f"{where}: {k}={v!r} is not a {defs[k].get('type')}")
        elif defs[k].get("one_of") and v not in defs[k]["one_of"]:
            p.append(f"{where}: {k}={v!r} not in {defs[k]['one_of']}")
    missing = [k for k, d in defs.items() if d.get("must_exist") and values.get(k) is None]
    if missing:
        p.append(f"{where}: required properties missing: {missing}")
    if "run" in defs and values.get("run") != run:
        p.append(f"{where}: run {values.get('run')!r} must be the adapter's run {run!r}")
    return p


def problems(effect: dict, onto_name: str, run: str) -> list[str]:
    onto = ontology(onto_name)
    by_label = {onto.label(nid): nid for nid in onto.nodes}
    rels_by_type: dict[str, list[dict]] = {}
    for r in onto.relationships.values():
        rels_by_type.setdefault(r["type"], []).append(r)
    p: list[str] = []
    seen_nodes, seen_rels = set(), set()
    for i, n in enumerate(effect.get("nodes", [])):
        where = f"nodes[{i}] {n.get('label')}"
        nid = by_label.get(n.get("label"))
        if nid is None:
            p.append(f"{where}: label is not in ontology {onto_name}")
            continue
        if sorted(n["key"]) != sorted(onto.key(nid)):
            p.append(f"{where}: key {sorted(n['key'])} must be the KEY {onto.key(nid)}")
        defs = onto.nodes[nid].get("properties", {})
        p += _props_problems(where, {**n["key"], **n["props"]}, defs, run)
        k = (n["label"], tuple(sorted(n["key"].items())))
        if k in seen_nodes:
            p.append(f"{where}: the same node is upserted twice in one effect")
        seen_nodes.add(k)
    node_keys = {(n["label"], tuple(sorted(n["key"].items()))) for n in effect.get("nodes", [])}
    for i, r in enumerate(effect.get("rels", [])):
        where = f"rels[{i}] {r.get('type')}"
        cands = rels_by_type.get(r.get("type"), [])
        match = [d for d in cands if onto.label(d["from"]["node"]) == r["from"]["label"]
                 and onto.label(d["to"]["node"]) == r["to"]["label"]]
        if not match:
            p.append(f"{where}: no {r.get('type')} from {r['from']['label']} to {r['to']['label']} in {onto_name}")
            continue
        d = match[0]
        key_props = next(c["properties"] for c in d["constraints"].values() if c["type"] == "KEY")
        if sorted(r["key"]) != sorted(key_props):
            p.append(f"{where}: key {sorted(r['key'])} must be the KEY {key_props}")
        p += _props_problems(where, {**r["key"], **r["props"]}, d.get("properties", {}), run)
        for end in ("from", "to"):
            e = r[end]
            if (e["label"], tuple(sorted(e["key"].items()))) not in node_keys:
                p.append(f"{where}: {end} node {e['label']} {e['key']} is not upserted by this effect")
        k = (r["type"], tuple(sorted(r["key"].items())))
        if k in seen_rels:
            p.append(f"{where}: the same relationship is upserted twice in one effect")
        seen_rels.add(k)
    return p


def _neo(v, t: str):
    if v is None:
        return None
    if t == "ZONED DATETIME":
        return datetime.fromisoformat(v)
    if t == "DATE":
        return date.fromisoformat(v)
    return v


def apply(effect: dict, onto_name: str, run: str) -> dict:
    """MERGE the effect into Neo4j under the adapter's run (twice: the second pass must change nothing), count what
    the graph then holds for the run, and delete the run again."""
    from graph import bundles
    from graph.connection import SCENARIO_DATABASE, assert_run_id, driver
    from graph.reset import reset

    assert_run_id(run)
    onto = ontology(onto_name)
    bundles.migrate(onto_name)  # the scenario database, never the database that holds the reference run
    by_label = {onto.label(nid): nid for nid in onto.nodes}

    def typed(label_or_rel: dict, values: dict) -> dict:
        return {k: _neo(v, label_or_rel.get(k, {}).get("type", "STRING")) for k, v in values.items()}

    # Apply under a scratch tenant per real tenant (N -> N@x-t30). Scenario bundles load the same source systems
    # through the same adapters, so their keys are the adapter's keys; the apply test must not meet them.
    def scratch(keyed: dict) -> dict:
        return {**keyed, "tenant": f"{keyed['tenant']}@{run}"} if "tenant" in keyed else keyed

    effect = {"nodes": [{**n, "key": scratch(n["key"]), "props": scratch(n["props"])}
                        for n in effect.get("nodes", [])],
              "rels": [{**r, "key": scratch(r["key"]), "props": scratch(r["props"]),
                        "from": {**r["from"], "key": scratch(r["from"]["key"])},
                        "to": {**r["to"], "key": scratch(r["to"]["key"])}} for r in effect.get("rels", [])]}
    drv, db = driver(write=True, database=SCENARIO_DATABASE)
    reset(run, database=SCENARIO_DATABASE)
    try:
        with drv, drv.session(database=db) as s:
            # Every node and relationship key must be free or already this run's: MERGE on a key another run owns
            # would take that record over, and the reset below would then delete it (demo42 and every bundle share
            # tenant N).
            taken = []
            for n in effect.get("nodes", []):
                defs = onto.nodes[by_label[n["label"]]].get("properties", {})
                keys = " AND ".join(f"n.{k} = $k.{k}" for k in n["key"])
                hit = s.run(f"MATCH (n:`{n['label']}`) WHERE {keys} AND n.run <> $run RETURN n.run AS run LIMIT 1",
                            k=typed(defs, n["key"]), run=run).single()
                if hit:
                    taken.append(f"{n['label']} {n['key']} (run {hit['run']})")
            for r in effect.get("rels", []):
                keys = " AND ".join(f"x.{k} = $k.{k}" for k in r["key"])
                hit = s.run(f"MATCH ()-[x:`{r['type']}`]->() WHERE {keys} AND x.run <> $run "
                            "RETURN x.run AS run LIMIT 1", k={k: _neo(v, "INTEGER" if k == "version" else "STRING")
                                                              for k, v in r["key"].items()}, run=run).single()
                if hit:
                    taken.append(f"{r['type']} {r['key']} (run {hit['run']})")
            if taken:
                raise RuntimeError(f"effect keys already belong to other runs; refusing to apply: {taken[:5]}")
            for _ in range(2):
                def work(tx):
                    for n in effect.get("nodes", []):
                        defs = onto.nodes[by_label[n["label"]]].get("properties", {})
                        keys = ", ".join(f"{k}: $k.{k}" for k in n["key"])
                        tx.run(f"MERGE (n:`{n['label']}` {{{keys}}}) SET n += $p",
                               k=typed(defs, n["key"]), p=typed(defs, n["props"])).consume()
                    for r in effect.get("rels", []):
                        d = next(x for x in onto.relationships.values() if x["type"] == r["type"]
                                 and onto.label(x["from"]["node"]) == r["from"]["label"]
                                 and onto.label(x["to"]["node"]) == r["to"]["label"])
                        fd = onto.nodes[by_label[r["from"]["label"]]]["properties"]
                        td = onto.nodes[by_label[r["to"]["label"]]]["properties"]
                        fk = ", ".join(f"{k}: $f.{k}" for k in r["from"]["key"])
                        tk = ", ".join(f"{k}: $t.{k}" for k in r["to"]["key"])
                        rk = ", ".join(f"{k}: $k.{k}" for k in r["key"])
                        res = tx.run(f"MATCH (a:`{r['from']['label']}` {{{fk}}}) MATCH (b:`{r['to']['label']}` {{{tk}}}) "
                                     f"MERGE (a)-[x:`{r['type']}` {{{rk}}}]->(b) SET x += $p RETURN count(x) AS c",
                                     f=typed(fd, r["from"]["key"]), t=typed(td, r["to"]["key"]),
                                     k=typed(d.get("properties", {}), r["key"]),
                                     p=typed(d.get("properties", {}), r["props"])).single()
                        if res["c"] != 1:
                            raise RuntimeError(f"relationship {r['type']} found no endpoints")
                s.execute_write(work)
            counts = s.run("MATCH (n) WHERE n.run = $run RETURN count(n) AS n", run=run).single()["n"], \
                s.run("MATCH ()-[r]->() WHERE r.run = $run RETURN count(r) AS r", run=run).single()["r"]
    finally:
        reset(run, database=SCENARIO_DATABASE)
    return {"nodes": counts[0], "relationships": counts[1]}
