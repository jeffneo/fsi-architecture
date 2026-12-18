"""`make demo SCENE=A|B|C|D|E|F|G` runs reference architecture A to G: its question, the baseline's answer and the
graph's answer, from the seeded run, through the same canonical tools the gateway uses. Read-only: run `make seed` first.

  A  payment P7 at decision time: direct prior-case lookup beside the two-hop device expansion
  B  who controls CO on 2026-06-01: recursive SQL over the system of record beside the bounded graph traversal
  C  FUND1's largest group exposure on 2026-06-01 and, with the B correction, on 2026-06-03: direct issuer
     aggregation and the one-level hierarchy join beside the graph's verified group assignment
  D  the recorded model comparison (make history && make models): baseline columns beside graph features at the same
     daily review budget, with paired day-level intervals and P7's explanation
  E  "Why did Atlas exceed 40% on June 1?" for the research persona: vector-only text retrieval beside graph
     retrieval (cited assertions, the exposure calculation and the evidence path); the gateway's render filter and
     the 30-question suite are `make research-suite`
  F  "What did the bad PX7 price touch, and who must hear about it?" for the data platform persona: the separate
     federated query, catalog search and entitlement checks beside GET /incidents/PX7/impact, with the dependencies
     the baseline missed. Needs make up (gateway, OpenFGA); uses Trino and DataHub when they run, else the run's files.
  G  "What changes if control means a stake above 50% instead of verified control?" for the portfolio risk persona:
     the same change made by hand in a SQL view, a BI metric and a Cypher query beside one definition change in the
     Ossie documents: GET /ontology/diff, B and C under both definitions, and the metric computed outside Neo4j through
     MetricFlow (with the ossie extra). On the seeded run nothing moves; apply the B correction to see June 3 move
     (tests/golden/test_scene_g.py does, then restores the run).
"""

from __future__ import annotations

import argparse
import json
import sys

from graph.connection import driver
from graph.tools import run_tool
from services.alerts.evaluate import assess
from services.ownership.control import control

AS_OF_B = "2026-06-01T00:00:00Z"
AS_OF_C = "2026-06-01T12:00:00Z"


def scene_a(s) -> dict:
    a = assess(s, "N", "P7")
    if a is None:
        raise SystemExit("P7 is not in the graph: run `make seed`")
    return {"question": "Should payment P7 (A1 -> A9) be held for review?",
            "decisionAsOf": a["decisionAsOf"],
            "baseline": {"method": "direct prior-case lookup on the payer", **a["baseline"]},
            "graph": {"method": "two-hop device expansion, hubs excluded before expansion", "paths": a["paths"],
                      "exclusions": a["exclusions"]},
            "evidenceIds": a["evidenceIds"]}


def scene_b(s, as_of: str = AS_OF_B) -> dict:
    from adapters.T07_postgresql import sync

    try:
        base = sync.baseline("N", "CO", as_of)
    except Exception as e:  # noqa: BLE001 - the baseline is optional here
        base = {"unavailable": str(e)}
    return {"question": f"Who ultimately controls CO as of {as_of}?",
            "baseline": {"method": "recursive SQL over PostgreSQL ownership rows (6 hops)", "rows": base},
            "graph": {"method": "bounded traversal over bitemporal ownership assertions",
                      **control(s, "N", "CO", as_of)}}


def scene_c(s, as_of: str = AS_OF_C) -> dict:
    from adapters.T07_postgresql import sync
    from services.exposure.exposure import exposure

    e = exposure(s, "N", "FUND1", as_of, parents=sync.hierarchy_parents("N", as_of))

    def top(rows, key):
        return [{key: r[key], "valueMinor": r["valueMinor"], "bps": r["bps"], "breached": r["breached"]} for r in rows]

    return {"question": f"Which group exposures in FUND1 exceed the {e['limitBps'] // 100}% limit as of {as_of}?",
            "snapshot": e["snapshot"], "totalMinor": e["totalMinor"], "currency": e["currency"],
            "baseline": {"direct issuer aggregation": top(e["direct"], "issuerId"),
                         "hierarchy join (one level, PostgreSQL)": top(e["hierarchyJoin"], "groupId")},
            "graph": {"method": "one verified ultimate group per position, alternate paths counted once",
                      "groups": [{k: g[k] for k in ("groupId", "valueMinor", "bps", "breached", "members")}
                                 for g in e["groups"]],
                      "disputed": e["disputed"], "unknown": e["unknown"], "breaches": e["breaches"],
                      "reconciliation": e["reconciliation"]},
            "evidenceIds": e["evidenceIds"],
            "note": "Group exposure assigns the full value of controlled issuers; a pro rata ownership view is a "
                    "different measure. Apply the B correction (make demo SCENE=B shows it) to see June 3."}


def scene_d(s) -> dict:
    rows = run_tool(s, "model_run_latest", tenant="N", modelRunId="")
    if not rows:
        return {"question": "Do graph features improve decisions at the same review budget?",
                "missing": "no model comparison recorded: run make history && make models"}
    r = json.loads(rows[0]["report"])
    pick = ("precision", "recall", "lossCaptured", "brier", "ci95")
    return {"question": "At the same review budget (top 1% of each day's payments), do graph features find more "
                        "confirmed fraud than the baseline columns?",
            "modelRunId": r["modelRunId"], "dataRun": r["dataRun"], "splits": r["splits"], "test": r["test"],
            "reviewBudget": r["reviewBudget"],
            "baseline": {"xgb-baseline": {k: r["models"]["xgb-baseline"][k] for k in pick}},
            "graph": {m: {k: v[k] for k in pick} for m, v in r["models"].items() if m != "xgb-baseline"},
            "lift (paired day-level bootstrap, 95%)": r["lift"],
            "unseenNetworks": {m: v["unseenNetworks"] for m, v in r["models"].items()},
            "explanation": r["explanation"], "notes": r["notes"]}


def scene_e(s, drv=None, db=None) -> dict:
    from services.retrieval.answer import ask
    from services.retrieval.scope import Context

    q, as_of = "Why did Atlas exceed 40% on June 1?", AS_OF_C
    keep = ("answerMode", "abstained", "abstentionReason", "answer", "citations", "calculation", "paths",
            "evidenceIds", "toolsCalled")
    out = {}
    for mode in ("text", "graph"):
        r = ask(s, drv, db, Context.for_persona("research"), q, as_of, mode)
        out[mode] = {k: r[k] for k in keep if r.get(k) not in (None, [], {})}
    return {"question": q, "asOf": as_of, "persona": "research",
            "baseline": {"method": "vector-only retrieval over authorized chunks", **out["text"]},
            "graph": {"method": "cited ownership assertions, the exposure job and the evidence path", **out["graph"]},
            "note": "This is the retrieval service's raw answer. POST /research/ask adds the gateway's render filter "
                    "and redaction; make research-suite runs all 30 questions through it."}


def scene_f(run: str = "demo42") -> dict:
    from jobs.f_impact import baseline

    out = baseline.run(run, write=False)
    b, deps = out["baseline"], out["dependencyCoverage"]
    return {"question": "What did the bad PX7 price touch, and who must hear about it?", "asOf": out["asOf"],
            "persona": "data_platform",
            "baseline": {"method": "separate federated query, catalog search and entitlement checks",
                         "via": {k: b[k]["via"] for k in ("federatedQuery", "catalogSearch", "entitlementChecks")},
                         "ms": b["ms"], "calls": b["calls"],
                         "overstatementMinor": b["federatedQuery"]["overstatementMinor"],
                         "reports": b["catalogSearch"]["reports"], "viewersNow": b["entitlementChecks"]["viewers"],
                         "missed": {k: v["missed"] for k, v in deps.items() if k != "overall" and v["missed"]}},
            "graph": {"method": "GET /incidents/PX7/impact: recorded valuation deltas, lineage, report coverage and "
                                "OpenFGA-confirmed entitlement paths", "ms": out["graph"]["ms"],
                      "calls": out["graph"]["calls"], "evidenceIds": out["graph"]["evidenceIds"]},
            "dependencyCoverage": deps["overall"]}


def scene_g(s, run: str = "demo42") -> dict:
    from jobs.g_definition import baseline
    from services import definitions, ontology_diff
    from services.exposure.exposure import exposure

    as_of = "2026-06-03T00:00:00Z"
    loaded = definitions.available(s, "N", as_of)
    per_definition = {}
    for d in loaded:
        e = exposure(s, "N", "FUND1", as_of, definition=d["definitionId"])
        b = control(s, "N", "CO", as_of, definition=d["definitionId"])
        per_definition[d["definitionId"]] = {
            "status": d["status"], "summary": d["summary"],
            "B controlPaths into CO": b["controlPaths"],
            "C groups": [{k: g[k] for k in ("groupId", "bps", "breached")} for g in e["groups"]],
            "C disputed": [{k: g[k] for k in ("groupId", "bps")} for g in e["disputed"]]}
    out = {"question": "What changes if control means a stake above 50% on every hop instead of verified control?",
           "asOf": as_of, "persona": "portfolio_risk", "definitions": per_definition}
    try:
        status, diff = ontology_diff.fetch("cf-control@1", "cf-control@2", as_of)
        out["graph"] = ontology_diff.summary(diff) if status == 200 else {"status": status, **diff}
    except OSError as e:
        out["graph"] = {"unavailable": f"gateway not reachable ({e}); run make up"}
    m = baseline.run(run, as_of)["manual"]
    out["baseline"] = {"method": "the same change made by hand in a SQL view, a BI metric and a Cypher query",
                       "systemsTouched": m["systemsTouched"], "edits": m["ruleOccurrencesEdited"],
                       "mismatchedFigures": m["mismatchedFigures"], "editsUntilConsistent": m["editsUntilConsistent"],
                       "steps": [{"after": x["after"], "AT bps": x["probeBps"]} for x in m["steps"]]}
    try:
        from adapters.T82_ossie import metric

        rep = metric.compute(run, as_of)
        out["externalMetric"] = {r["definitionId"]: {"groups": r["groups"], "matchesGraph": r["matchesGraph"]}
                                 for r in rep["versions"].values()}
    except ImportError:
        out["externalMetric"] = "needs the ossie extra: make metric-external"
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scene", required=True, choices=["A", "B", "C", "D", "E", "F", "G"])
    ap.add_argument("--run", default="demo42")
    a = ap.parse_args(argv)
    if a.scene == "F":
        print(json.dumps(scene_f(a.run), indent=2, default=str))
        return 0
    drv, db = driver()
    with drv, drv.session(database=db) as s:
        out = scene_e(s, drv, db) if a.scene == "E" else scene_g(s, a.run) if a.scene == "G" else \
            {"A": scene_a, "B": scene_b, "C": scene_c, "D": scene_d}[a.scene](s)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
