"""Generic loader driven by the ontology's data_source_mappings (docs/adr/000).

Reads seed/out/<run>/ (written by seed.generate), verifies checksums against the manifest and writes every
file-fed mapping (tables not owned by a feed in contracts/feeds.yaml) in listed order (nodes before relationships) inside one transaction. Fails, writing nothing, when:
- a checksum or column header does not match,
- a value violates a property's type or one_of,
- a node key already belongs to a different run,
- a relationship row cannot find both endpoints.
A relationship row whose endpoint identifier columns are empty is not applicable and is skipped (counted).

Usage: python -m graph.load --run demo42
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from datetime import date, datetime
from pathlib import Path

from graph.connection import UnsafeTarget, assert_run_id, driver
from graph.ontology import Ontology

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "seed/out"
EVIDENCE = ROOT / "evidence/runs"


class LoadError(RuntimeError):
    pass


def convert(value: str, prop: dict, where: str):
    if value == "":
        return None
    t = prop.get("type", "STRING")
    try:
        if t == "STRING":
            v = value
        elif t == "INTEGER":
            v = int(value)
        elif t == "BOOLEAN":
            if value not in ("true", "false"):
                raise ValueError(value)
            v = value == "true"
        elif t == "ZONED DATETIME":
            v = datetime.fromisoformat(value)
            if v.tzinfo is None:
                raise ValueError("missing timezone")
        elif t == "DATE":
            v = date.fromisoformat(value)
        elif t == "FLOAT":
            v = float(value)
        elif t.startswith("LIST<") and t[5:-1] in ("STRING", "INTEGER", "FLOAT"):
            # a list cell is a JSON array, e.g. ["a","b"] or [1,2]
            v = json.loads(value)
            inner = {"STRING": str, "INTEGER": int, "FLOAT": (int, float)}[t[5:-1]]
            if not isinstance(v, list) or not all(isinstance(x, inner) and not isinstance(x, bool) for x in v):
                raise ValueError("not a JSON array of " + t[5:-1])
            v = [float(x) for x in v] if t == "LIST<FLOAT>" else v
        else:
            raise LoadError(f"{where}: loader does not support type {t}")
    except ValueError as e:
        raise LoadError(f"{where}: {value!r} is not a valid {t} ({e})") from None
    if prop.get("one_of") and v not in prop["one_of"]:
        raise LoadError(f"{where}: {value!r} not in {prop['one_of']}")
    return v


def _ends(onto: Ontology, row: dict, idents: list[dict], node_id: str, where: str) -> dict:
    nprops = onto.nodes[node_id]["properties"]
    return {x["node_property"]: convert(row[x["relationship_column"]], nprops[x["node_property"]],
                                        f"{where} {x['relationship_column']}") for x in idents}


def _map_literal(var: str, keys: list[str]) -> str:
    return "{" + ", ".join(f"{k}: row.{var}.{k}" for k in keys) + "}"


def read_run(run: str) -> tuple[dict, dict[str, list[dict]]]:
    d = OUT / run
    man_path = d / "manifest.json"
    if not man_path.exists():
        raise LoadError(f"no generated data for run {run}: run `make seed` (seed.generate) first")
    man = json.loads(man_path.read_text())
    if man["run"] != run:
        raise LoadError(f"manifest is for run {man['run']}, not {run}")
    tables = {}
    for name, digest in man["sha256"].items():
        data = (d / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise LoadError(f"checksum mismatch for {name}")
        tables[name.removesuffix(".csv")] = list(csv.DictReader(data.decode().splitlines()))
    return man, tables


def plan(onto: Ontology, run: str, tables: dict[str, list[dict]], skip: frozenset[str] = frozenset()) -> list[dict]:
    steps = []
    for m in onto.mappings("seed"):
        table = m["table"]
        if table in skip:
            continue
        declared = [c["name"] for c in onto.tables[table]["columns"]]
        rows = tables.get(table, [])
        if rows and list(rows[0].keys()) != declared:
            raise LoadError(f"table {table}: header {list(rows[0].keys())} != ontology columns {declared}")
        if m["type"] == "NODE":
            target = onto.nodes[m["node"]]
            props = target["properties"]
            keys = m["identifying_properties"]
            batch = []
            for i, r in enumerate(rows):
                where = f"{table}.csv row {i + 2}"
                vals = {p: convert(r[pm["column"]], props[p], f"{where} {p}") for p, pm in m["properties"].items()}
                if vals.get("run") != run:
                    raise LoadError(f"{where}: run {vals.get('run')!r} != {run!r}")
                batch.append({"k": {k: vals[k] for k in keys},
                              "p": {k: v for k, v in vals.items() if k not in keys and v is not None}})
            labels = [onto.label(m["node"]), *onto.implied_labels(m["node"])]
            cypher = (f"UNWIND $rows AS row MERGE (n:`{labels[0]}` {_map_literal('k', keys)}) SET n += row.p"
                      + "".join(f" SET n:`{lab}`" for lab in labels[1:]) + " RETURN count(n) AS written")
            steps.append({"mapping": m["id"], "kind": "NODE", "label": labels[0], "keys": keys, "rows": batch,
                          "skipped": 0, "cypher": cypher})
        elif m["type"] == "RELATIONSHIP":
            rel = onto.relationships[m["relationship"]]
            props = rel["properties"]
            fn, tn = rel["from"]["node"], rel["to"]["node"]
            batch, skipped = [], 0
            for i, r in enumerate(rows):
                where = f"{table}.csv row {i + 2}"
                ident_cols = [x["relationship_column"] for x in m["from_node_identifier"] + m["to_node_identifier"]]
                if any(r[c] == "" for c in ident_cols):
                    skipped += 1
                    continue

                vals = {p: convert(r[pm["column"]], props[p], f"{where} {p}") for p, pm in m["properties"].items()}
                keys = m["identifying_properties"]
                batch.append({"f": _ends(onto, r, m["from_node_identifier"], fn, where),
                              "t": _ends(onto, r, m["to_node_identifier"], tn, where),
                              "k": {k: vals[k] for k in keys},
                              "p": {k: v for k, v in vals.items() if k not in keys and v is not None}})
            fkeys = [x["node_property"] for x in m["from_node_identifier"]]
            tkeys = [x["node_property"] for x in m["to_node_identifier"]]
            cypher = (f"UNWIND $rows AS row "
                      f"MATCH (a:`{onto.label(fn)}` {_map_literal('f', fkeys)}) "
                      f"MATCH (b:`{onto.label(tn)}` {_map_literal('t', tkeys)}) "
                      f"MERGE (a)-[r:`{rel['type']}` {_map_literal('k', m['identifying_properties'])}]->(b) "
                      f"SET r += row.p RETURN count(r) AS written")
            steps.append({"mapping": m["id"], "kind": "RELATIONSHIP", "type": rel["type"], "rows": batch,
                          "skipped": skipped, "cypher": cypher})
    return steps


def file_tables_skip() -> frozenset[str]:
    """Tables owned by a source feed (contracts/feeds.yaml) are written by graph/sink.py, not by this loader."""
    import yaml
    feeds = yaml.safe_load((ROOT / "contracts/feeds.yaml").read_text())["feeds"]
    return frozenset(t for f in feeds.values() for t in f["tables"])


def load(run: str, phase: str = "all", include_feeds: bool = False, chunk: int | None = None) -> dict:
    """phase: all, nodes or relationships. Seeding runs nodes, then the feeds, then relationships, because file
    relationships can end on feed nodes (Security ISSUED_BY Party) and feed relationships on file nodes (Chunk).

    include_feeds loads the feed-owned tables from the files too: scale-test history (architecture D) is bulk-loaded this way
    rather than replayed event by event through the sinks, which would take hours at standard scale. chunk commits
    every `chunk` rows of a step in its own transaction (still checked against other runs per chunk); None keeps one
    transaction for the whole load."""
    if phase not in ("all", "nodes", "relationships"):
        raise ValueError(f"phase {phase!r} must be all, nodes or relationships")
    assert_run_id(run)
    onto = Ontology.load().validate()
    man, tables = read_run(run)
    skip = frozenset() if include_feeds else file_tables_skip()
    steps = plan(onto, run, tables, skip)
    if phase != "all":
        steps = [st for st in steps if st["kind"] == ("NODE" if phase == "nodes" else "RELATIONSHIP")]
    drv, db = driver(write=True)

    def work(tx):
        return work_steps(tx, steps)

    def work_steps(tx, steps):
        # refuse to merge into nodes owned by another run
        for s in steps:
            if s["kind"] != "NODE" or not s["rows"]:
                continue
            q = (f"UNWIND $rows AS row MATCH (n:`{s['label']}` {_map_literal('k', s['keys'])}) "
                 f"WHERE n.run <> $run RETURN n.run AS run, count(*) AS c")
            clash = tx.run(q, rows=s["rows"], run=run).data()
            if clash:
                raise LoadError(f"{s['label']} keys already belong to other runs {clash}; reset that run first")
        results = []
        for s in steps:
            written = tx.run(s["cypher"], rows=s["rows"]).single()["written"] if s["rows"] else 0
            if written != len(s["rows"]):
                raise LoadError(f"{s['mapping']}: wrote {written} of {len(s['rows'])} rows (missing endpoints?)")
            results.append({"mapping": s["mapping"], "written": written, "skipped": s["skipped"]})
        return results

    def chunked(session):
        results = []
        for s in steps:
            written = 0
            for i in range(0, len(s["rows"]), chunk):
                part = {**s, "rows": s["rows"][i:i + chunk]}
                written += session.execute_write(lambda tx, st=part: work_steps(tx, [st]))[0]["written"]
            results.append({"mapping": s["mapping"], "written": written, "skipped": s["skipped"]})
        return results

    with drv, drv.session(database=db) as session:
        results = session.execute_write(work) if chunk is None else chunked(session)
    report = {"run": run, "phase": phase, "combinedSha256": man["combinedSha256"], "fixtures": man["fixtures"],
              "feedTablesSkipped": sorted(skip), "chunk": chunk,
              "ontologyVersion": onto.doc["version"], "mappings": results,
              "nodesWritten": sum(r["written"] for r, s in zip(results, steps) if s["kind"] == "NODE"),
              "relationshipsWritten": sum(r["written"] for r, s in zip(results, steps) if s["kind"] == "RELATIONSHIP")}
    out = EVIDENCE / run
    out.mkdir(parents=True, exist_ok=True)
    (out / f"load-{phase}.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--phase", default="all", choices=["all", "nodes", "relationships"])
    a = ap.parse_args(argv)
    try:
        rep = load(a.run, a.phase)
    except (LoadError, UnsafeTarget, ValueError) as e:
        print(f"load: FAILED, nothing written: {e}", file=sys.stderr)
        return 1
    print(f"load: run {rep['run']} ({','.join(rep['fixtures'])}): {rep['nodesWritten']} nodes, "
          f"{rep['relationshipsWritten']} relationships merged ({rep['phase']}); evidence/runs/{rep['run']}/load-{rep['phase']}.json")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
