"""Architecture G baseline: the same definition change made by hand, across a SQL view, a BI metric and a Cypher query.

Without the ontology, the control rule lives in every system that computes group exposure, each written in its own
language and kept by its own team (jobs/g_definition/manual: a warehouse view, a BI metric definition, a Cypher query;
all three implement cf-control@1). The change request is cf-control@2: "control is a stake above 5000 bps on every
hop". The harness makes the edits a person would make, one system at a time, and after every edit computes the
figure each system now gives, beside the ontology path's answer for cf-control@2 (the canonical tool group_exposure
with definitionId). It measures:

- systems touched and rule occurrences edited, by hand, against the ontology path (one place: contracts/ossie);
- mismatched figures: after each edit, the systems whose figure differs from the reference, and whether the systems
  disagree with each other;
- edits until the answer is consistent. The time a person needs to find and edit each copy is not measured: only
  the scripted edits' wall-clock is recorded, and it is labelled as such.

Edits go to temporary copies; the committed files stay at cf-control@1. PostgreSQL work happens in a transaction that
is rolled back. The figures only move when the B correction is applied (as of 2026-06-03), since on 2026-06-01 both
definitions give the same groups: the golden test applies it.

Usage: uv run python -m jobs.g_definition.baseline --run demo42 --as-of 2026-06-03T00:00:00Z
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import yaml

from adapters.T07_postgresql import sync
from adapters.T82_ossie import metric
from graph.connection import assert_run_id

ROOT = Path(__file__).resolve().parents[2]
MANUAL = Path(__file__).resolve().parent / "manual"
EVIDENCE = ROOT / "evidence/runs"
TARGET = "cf-control@2"
COPIES = {
    "sql": {"system": "PostgreSQL warehouse view", "file": "issuer_group_view.sql", "team": "warehouse"},
    "bi": {"system": "BI metric definition", "file": "group_exposure_metric.yaml", "team": "BI"},
    "cypher": {"system": "Cypher query outside the ontology", "file": "group_exposure.cypher", "team": "graph"},
}
# The edits a person makes for cf-control@2, in the order the change request reaches each team.
EDITS = [
    ("sql", "WHERE verified_control\n", "WHERE stake_bps > 5000\n"),
    ("bi", "link_filter: verified_control", "link_filter: stake_bps > 5000"),
    ("cypher", "WHERE a.verifiedControl AND", "WHERE a.stakeBps > 5000 AND"),
    ("cypher", "WHERE u.verifiedControl AND", "WHERE u.stakeBps > 5000 AND"),
]
GROUP_SQL = """SELECT g.group_id, SUM(p.market_value_minor) FROM g_semantic.positions p
LEFT JOIN {view} g ON g.issuer_id = p.issuer_id GROUP BY g.group_id"""


def bi_view_sql(spec: dict) -> str:
    """Render the BI metric's hierarchy to a view, as the BI tool would."""
    h = spec["hierarchy"]
    t = spec["measure"]["table"]
    return f"""CREATE OR REPLACE VIEW g_semantic.bi_issuer_group AS
WITH RECURSIVE ctl AS (SELECT {h['parent']} AS parent, {h['child']} AS child FROM {h['links']} WHERE {h['link_filter']}),
lvl (leaf, node, n, seen) AS (
  SELECT DISTINCT {h['leaf']}, {h['leaf']}, 0, ARRAY[{h['leaf']}] FROM {t} WHERE {h['leaf']} IS NOT NULL
  UNION ALL
  SELECT l.leaf, c.parent, l.n + 1, l.seen || c.parent FROM lvl l JOIN ctl c ON c.child = l.node
  WHERE l.n < {int(h['max_levels'])} AND NOT c.parent = ANY (l.seen))
SELECT leaf AS {h['leaf']}, min(node) AS {spec['dimension']} FROM lvl l
WHERE NOT EXISTS (SELECT 1 FROM ctl c WHERE c.child = l.node)
GROUP BY leaf HAVING count(DISTINCT node) = 1"""


def figures(conn, session, texts: dict[str, str], params: dict) -> dict[str, dict]:
    conn.execute(texts["sql"])
    conn.execute(bi_view_sql(yaml.safe_load(texts["bi"])))
    out = {}
    for key, view in (("sql", "g_semantic.manual_issuer_group"), ("bi", "g_semantic.bi_issuer_group")):
        out[key] = {g: int(v) for g, v in conn.execute(GROUP_SQL.format(view=view)).fetchall()}
    rows = session.execute_read(lambda tx: tx.run(texts["cypher"], params).data())
    out["cypher"] = {r["groupId"]: r["valueMinor"] for r in rows}
    return out


def run(run_id: str, as_of: str, tenant: str = "N", portfolio: str = "FUND1", probe: str = "AT") -> dict:
    from graph.connection import driver

    assert_run_id(run_id)
    snapshot, rows = metric.holdings(run_id, tenant, portfolio, as_of)
    total = sum(r["market_value_minor"] for r in rows)
    reference, _ = metric.graph_groups(tenant, portfolio, snapshot, as_of, TARGET)
    before, _ = metric.graph_groups(tenant, portfolio, snapshot, as_of, "cf-control@1")
    texts = {k: (MANUAL / c["file"]).read_text() for k, c in COPIES.items()}
    params = {"tenant": tenant, "portfolioId": portfolio, "snapshotId": snapshot, "asOf": as_of}
    steps = []
    t0 = time.perf_counter()
    drv, db = driver()[:2]
    with drv, drv.session(database=db) as session, sync.connect(write=True) as conn, \
            conn.transaction(force_rollback=True):
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('cf.g_semantic'))")
        metric.stage(conn, run_id, tenant, as_of, rows, [])

        def observe(after: str | None):
            f = figures(conn, session, texts, params)
            off = sorted(k for k, g in f.items() if g != reference)
            steps.append({"after": after, "probeBps": {k: metric.bps(g.get(probe, 0), total) for k, g in f.items()},
                          "systemsDisagree": len({json.dumps(sorted(g.items(), key=str)) for g in f.values()}) > 1,
                          "differFromReference": off, "groups": f})

        observe(None)
        for i, (key, old, new) in enumerate(EDITS, 1):
            if texts[key].count(old) != 1:
                raise ValueError(f"edit {i} expects one occurrence of {old!r} in {COPIES[key]['file']}")
            texts[key] = texts[key].replace(old, new)
            observe(f"edit {i}: {COPIES[key]['system']}")
    seconds = time.perf_counter() - t0
    edits_to_consistent = next((i for i, s in enumerate(steps) if not s["differFromReference"]), None)
    mismatched = sum(len(s["differFromReference"]) for s in steps[1:])
    return {
        "run": run_id, "tenant": tenant, "portfolioId": portfolio, "snapshotId": snapshot, "asOf": as_of,
        "change": {"from": "cf-control@1", "to": TARGET, "probeGroup": probe},
        "reference": {"method": "ontology path: canonical tool group_exposure with definitionId " + TARGET,
                      "probeBps": metric.bps(reference.get(probe, 0), total),
                      "groups": reference, "before": before},
        "definitionMovesFigures": reference != before,
        "manual": {
            "systemsTouched": len(COPIES), "teams": sorted({c["team"] for c in COPIES.values()}),
            "ruleOccurrencesEdited": len(EDITS),
            "copies": [{"key": k, **c, "occurrences": sum(1 for e in EDITS if e[0] == k)} for k, c in COPIES.items()],
            "steps": steps,
            "editsUntilConsistent": edits_to_consistent,
            "mismatchedFigures": mismatched,
            "inconsistentStates": sum(1 for s in steps[1:] if s["systemsDisagree"]),
            "scriptedSeconds": round(seconds, 2),
            "humanTime": "not measured: finding and editing each copy by hand is the real cost and is not timed",
        },
        "ontology": {
            "systemsTouched": 1,
            "artifacts": ["contracts/ossie/cf-control.v2.ontology.yaml", "contracts/ossie/cf-control.v2.mapping.yaml",
                          "contracts/ossie/cf-holdings.v2.semantic_model.yaml"],
            "regenerated": "make contracts (graph/generated/definitions.json, ontology/cf-control.v2.yaml)",
            "consumers": ["gateway B, C, E and GET /ontology/diff", "services/ownership, services/exposure",
                          "services/retrieval", "jobs/c_exposure (Spark)", "adapters/T82_ossie/metric (MetricFlow)"],
            "editsUntilConsistent": 0,
            "note": "every consumer takes the definition by ID and states it; choosing cf-control@2 is a parameter, "
                    "not an edit, and the approved definition stays the default until it is approved",
        },
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--tenant", default="N")
    ap.add_argument("--portfolio", default="FUND1")
    ap.add_argument("--as-of", default="2026-06-03T00:00:00Z")
    a = ap.parse_args(argv)
    rep = run(a.run, a.as_of, a.tenant, a.portfolio)
    stamp = a.as_of.replace("-", "").replace(":", "")
    (EVIDENCE / a.run).mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / a.run / f"g-manual-change-{a.portfolio}-{stamp}.json"
    path.write_text(json.dumps(rep, indent=2, default=str) + "\n")
    m = rep["manual"]
    print(f"reference ({rep['change']['to']}): {rep['change']['probeGroup']} {rep['reference']['probeBps'] / 100:g}%"
          + ("" if rep["definitionMovesFigures"] else " (the definitions agree at this date: nothing moves)"))
    for s in m["steps"]:
        print(f"  {s['after'] or 'before any edit':45} " + ", ".join(f"{k} {v / 100:g}%" for k, v in s["probeBps"].items())
              + (f"  differ: {s['differFromReference']}" if s["differFromReference"] else "  consistent"))
    print(f"manual: {m['systemsTouched']} systems, {m['ruleOccurrencesEdited']} edits, {m['mismatchedFigures']} "
          f"mismatched figures, consistent after {m['editsUntilConsistent']} edits; ontology: 1 system, 0 edits")
    print(f"evidence: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
