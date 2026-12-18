"""Architecture A local profile: deterministic file replay through the same sink statements the Kafka connector runs.

Reads the stream feed tables (contracts/feeds.yaml transport: stream) of a generated run, turns each row into the event
that would be published to its topic, orders events by observedAt (then feed, table, key) and applies them. After each
payment it runs the architecture A decision (services/alerts) as of the payment's arrival and opens at most one review.
Outgoing alerts are appended to evidence/runs/<run>/alerts.v1.jsonl, the local stand-in for the alerts.v1 topic.

Usage:
  python -m adapters.T05_kafka.replay --run demo42 [--times 2]      replay the run's stream tables
  python -m adapters.T05_kafka.replay --run demo42 --inject a-reversal  inject a fixture's events (run stamped)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from graph.connection import UnsafeTarget, assert_run_id, driver
from graph.load import LoadError, read_run
from graph.ontology import Ontology
from graph.sink import apply_events, event_from_row, event_key, feeds
from services.alerts.evaluate import assess, raise_alert

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "seed/fixtures"
EVIDENCE = ROOT / "evidence/runs"


def stream_tables() -> list[tuple[str, str, str]]:
    """(feed, topic, table) for every stream feed table, in feed order."""
    return [(fid, f["topic"], t) for fid, f in feeds()["feeds"].items() if f["transport"] == "stream"
            for t in f["tables"]]


def run_events(run: str) -> list[dict]:
    onto = Ontology.load().validate()
    _, tables = read_run(run)
    order = {t: i for i, (_, _, t) in enumerate(stream_tables())}
    events = [event_from_row(onto, t, r) for _, _, t in stream_tables() for r in tables.get(t, [])]
    return sorted(events, key=lambda e: (e["observedAt"], order[e["table"]], e["tenant"], e["sourceId"],
                                         e["version"]))


def write_events(run: str) -> Path:
    """The ordered stream events of a run as JSONL: what Kafka would carry, and what the gateway's replay reads."""
    path = ROOT / "seed/out" / run / "events.jsonl"
    path.write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in run_events(run)))
    return path


def fixture_events(run: str, fixture: str) -> list[dict]:
    path = FIXTURES / fixture / "events.jsonl"
    if not path.exists():
        raise LoadError(f"fixture {fixture} has no events.jsonl")
    return [json.loads(x) | {"run": run} for x in path.read_text().splitlines() if x.strip()]


def statements() -> dict[str, str]:
    gen = json.loads((ROOT / "graph/generated/sink.json").read_text())
    return {t: v["statement"] for t, v in gen["tables"].items()}


def replay(run: str, events: list[dict], times: int = 1) -> dict:
    assert_run_id(run)
    if any(e.get("run") != run for e in events):
        raise LoadError(f"every event must carry run {run!r}")
    stmts = statements()
    alerts_out = EVIDENCE / run / "alerts.v1.jsonl"
    alerts_out.parent.mkdir(parents=True, exist_ok=True)
    raised = {"opened": 0, "alreadyOpen": 0}
    drv, db = driver(write=True)
    with drv, drv.session(database=db) as s:

        def after(ev: dict, existed: bool) -> None:
            if ev["table"] != "payments":
                return
            a = assess(s, ev["tenant"], ev["id"])
            res = raise_alert(s, ev["tenant"], a, source=ev["source"])
            if res is None:
                return
            if res["created"]:
                raised["opened"] += 1
                with alerts_out.open("a") as f:
                    f.write(json.dumps({"key": f"{ev['tenant']}:{ev['id']}", "alert": res, "paths": a["paths"],
                                        "decisionAsOf": a["decisionAsOf"]}) + "\n")
            else:
                raised["alreadyOpen"] += 1

        passes = [apply_events(s, events, stmts, after=after) for _ in range(times)]
    rep = {"run": run, "events": len(events), "times": times, "passes": [p.as_dict() for p in passes],
           "alerts": raised, "rejected": [r for p in passes for r in p.rejected],
           "pending": [r for p in passes for r in p.pending],
           "topics": sorted({t for _, t, _ in stream_tables()}),
           "keys": sorted({event_key(e["table"], e) for e in events if e["table"] == "payments"})}
    return rep


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--times", type=int, default=1)
    ap.add_argument("--inject", help="fixture directory with events.jsonl, e.g. a-reversal")
    a = ap.parse_args(argv)
    try:
        events = fixture_events(a.run, a.inject) if a.inject else run_events(a.run)
        rep = replay(a.run, events, a.times)
    except (LoadError, UnsafeTarget, ValueError) as e:
        print(f"replay: FAILED: {e}", file=sys.stderr)
        return 1
    out = EVIDENCE / a.run / ("replay-" + (a.inject or "stream") + ".json")
    out.write_text(json.dumps(rep, indent=2) + "\n")
    p = rep["passes"]
    print(f"replay: run {a.run} {rep['events']} events x{a.times}: "
          + "; ".join(f"pass {i + 1} accepted {x['accepted']} duplicate {x['duplicate']} rejected {x['rejected']} "
                      f"pending {x['pendingRetry']}" for i, x in enumerate(p))
          + f"; alerts opened {rep['alerts']['opened']}, already open {rep['alerts']['alreadyOpen']}")
    return 1 if rep["pending"] or rep["rejected"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
