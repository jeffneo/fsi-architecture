"""Run controls (README "Guided walkthrough" and M7): the run's state, read from the systems themselves, and the
operations that move it. Every operation is scoped to one exact synthetic run ID and to local write targets.

States, derived (never remembered by the console service, so `make seed` or a test run cannot leave it wrong):
  original        the seeded run: no correction written to the PostgreSQL source
  corrected       the B correction is written to the source and applied to the graph (README: before walking through G)
  paused          the T07 feed is paused; anything written to the source waits, and every response reports stale
  filing-removed  filing F2 (Bridge Group -> Coral Components, 60% with verified control) is gone from the document
                  store, so the assistant must abstain on the ownership chain it supported

Failure injection (the last step of the README "Guided walkthrough"): pause ingestion, remove a filing. Recovery is reset to the known snapshot: delete the
run everywhere (Neo4j, PostgreSQL, OpenFGA) and seed it again.
"""

from __future__ import annotations

import threading
import time

from adapters.T07_postgresql import sync
from graph.connection import assert_run_id, driver
from graph.tools import run_tool

CORRECTION = "b-correction"
FILING = ("N", "F2")  # tenant, document: the filing behind hop BR-CO, cited by the architecture E answer
STATES = ("original", "corrected", "paused", "filing-removed")

_lock = threading.Lock()  # one control operation at a time; reads (status) do not take it


class ControlError(RuntimeError):
    pass


def status(run: str) -> dict:
    """What the systems say right now, and the state name that follows from it."""
    assert_run_id(run)
    drv, db = driver()
    with drv, drv.session(database=db) as s:
        wm = next((w for w in run_tool(s, "source_watermarks", run=run) if w["feed"] == sync.FEED), None)
        filing = s.run("MATCH (d:Document {tenant: $t, id: $id, run: $run}) RETURN count(d) AS c",
                       t=FILING[0], id=FILING[1], run=run).single()["c"]
    if wm is None:
        return {"run": run, "seeded": False, "state": None, "correctionWritten": False, "correctionApplied": False,
                "paused": False, "pendingEvents": 0, "filingRemoved": False, "watermark": None}
    with sync.connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*), coalesce(max(outbox_id), 0) FROM outbox WHERE run = %s", (run,))
        written, head = cur.fetchone()
    paused = wm["pausedAt"] is not None
    applied = written > 0 and wm["position"] >= head
    out = {"run": run, "seeded": True, "correctionWritten": written > 0, "correctionApplied": applied,
           "paused": paused, "pausedAt": wm["pausedAt"], "pendingEvents": wm["pendingEvents"],
           "filingRemoved": filing == 0, "watermark": wm}
    out["state"] = ("filing-removed" if out["filingRemoved"] else "paused" if paused
                    else "corrected" if applied else "original")
    return out


def _timed(name: str, fn, *args) -> dict:
    t0 = time.perf_counter()
    with _lock:
        detail = fn(*args)
    return {"operation": name, "ms": round((time.perf_counter() - t0) * 1000), "detail": detail}


def reset(run: str) -> dict:
    """Back to the known snapshot: delete the run from Neo4j, PostgreSQL and OpenFGA, then seed it again."""
    from adapters.T80_openfga import fga
    from graph.reset import reset as graph_reset
    from seed.pipeline import seed_run

    def go(run):
        assert_run_id(run)
        graph = graph_reset(run)
        sync.reset(run)
        stores = fga.reset(run)
        report = seed_run(run, quiet=True)
        return {"deletedNodes": graph["deleted"], "deletedStores": len(stores["deletedStores"]),
                "seededRows": sum(report["manifest"]["rows"].values()),
                "watermark": report["bootstrap"]["watermark"]}

    return _timed("reset", go, run)


def correct(run: str) -> dict:
    """Write the B correction to the source system and let the feed apply it (it waits while the feed is paused)."""
    def go(run):
        assert_run_id(run)
        written = sync.correct(run, CORRECTION)["written"]
        applied = sync.apply(run)
        return {"written": written, "applied": applied.get("accepted", 0), "paused": bool(applied.get("paused")),
                "pendingEvents": applied.get("pendingEvents", 0)}

    return _timed("correct", go, run)


def pause(run: str) -> dict:
    return _timed("pause-ingestion", sync.pause, run)


def resume(run: str) -> dict:
    def go(run):
        r = sync.resume(run)
        return {"resumed": True, "applied": r.get("accepted", 0), "watermark": r.get("watermark")}

    return _timed("resume-ingestion", go, run)


def remove_filing(run: str) -> dict:
    """Delete filing F2 and its passages from the run's document store in the graph. Reset brings it back."""
    def go(run):
        assert_run_id(run)
        drv, db = driver(write=True)
        with drv, drv.session(database=db) as s:
            rec = s.run("""
                MATCH (d:Document {tenant: $t, id: $id, run: $run})
                OPTIONAL MATCH (c:Chunk {run: $run})-[:PART_OF]->(d)
                WITH d, collect(c) AS chunks
                FOREACH (c IN chunks | DETACH DELETE c)
                DETACH DELETE d
                RETURN size(chunks) AS chunks""", t=FILING[0], id=FILING[1], run=run).single()
        if rec is None:
            raise ControlError(f"filing {FILING[1]} is not in run {run} (already removed? reset brings it back)")
        return {"tenant": FILING[0], "docId": FILING[1], "chunksDeleted": rec["chunks"]}

    return _timed("remove-filing", go, run)


def enter(run: str, state: str) -> list[dict]:
    """Reach one of STATES from a fresh reset (end-to-end verification and recording use this; the console moves step by step)."""
    if state not in STATES:
        raise ControlError(f"state must be one of {STATES}")
    ops = [reset(run)]
    if state == "corrected":
        ops.append(correct(run))
    elif state == "paused":
        ops += [pause(run), correct(run)]
    elif state == "filing-removed":
        ops.append(remove_filing(run))
    got = status(run)["state"]
    if got != state:
        raise ControlError(f"expected state {state}, the systems report {got}")
    return ops
