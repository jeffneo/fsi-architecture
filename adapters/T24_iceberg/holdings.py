"""Architecture C holdings feed (contracts/feeds.yaml transport: lake), local profile.

The flagship path (adapters/T24_iceberg/lake.py) publishes the holdings tables to the lake as Parquet, registers them
as Iceberg tables, reads them back pinned to the recorded Iceberg snapshot IDs and writes them with Spark through the
Neo4j connector. This module is the local profile of the same feed: it applies the same rows, in the same table order,
through the same generated statements, without Spark. Both paths must produce the same graph.

Usage: python -m adapters.T24_iceberg.holdings --run demo42
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from graph.connection import assert_run_id, driver
from graph.load import LoadError, read_run
from graph.ontology import Ontology
from graph.sink import apply_events, event_from_row, feeds

ROOT = Path(__file__).resolve().parents[2]
FEED = "holdings"


def tables() -> list[str]:
    return list(feeds()["feeds"][FEED]["tables"])


def run_events(run: str, pins: dict[str, dict] | None = None) -> list[dict]:
    """The run's holdings rows as events, nodes first (feed table order), then by key. pins: snapshotId -> {tableName,
    tableSnapshotId} recorded by the lake path, stamped on the matching snapshots rows."""
    onto = Ontology.load().validate()
    _, rows = read_run(run)
    out = []
    for t in tables():
        evs = [event_from_row(onto, t, r) for r in rows.get(t, [])]
        if t == "snapshots" and pins:
            evs = [e | {k: v for k, v in pins.get(e["id"], {}).items()} for e in evs]
        out += sorted(evs, key=lambda e: (e["tenant"], e["sourceId"], e["version"]))
    return out


def statements() -> dict[str, str]:
    gen = json.loads((ROOT / "graph/generated/sink.json").read_text())
    return {t: spec["statement"] for t, spec in gen["tables"].items() if spec["feed"] == FEED}


def apply(run: str, events: list[dict] | None = None) -> dict:
    assert_run_id(run)
    events = run_events(run) if events is None else events
    drv, db = driver(write=True)
    with drv, drv.session(database=db) as s:
        out = apply_events(s, events, statements())
    rep = {"feed": FEED, "events": len(events), "accepted": out.accepted, "duplicate": out.duplicate,
           "rejected": [{"code": r["code"], "error": r["error"], "key": _key(r["event"])} for r in out.rejected],
           "pending": [_key(p["event"]) for p in out.pending]}
    if rep["rejected"] or rep["pending"]:
        raise LoadError(f"holdings feed left rejected/pending rows: {rep['rejected'] or rep['pending']}")
    return rep


def _key(ev: dict) -> str:
    return f"{ev.get('table')}:{ev.get('tenant')}:{ev.get('sourceId')}:v{ev.get('version')}"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="demo42")
    a = ap.parse_args(argv)
    print(json.dumps(apply(a.run), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
