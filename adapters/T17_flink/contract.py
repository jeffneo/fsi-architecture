"""T17 Apache Flink: keyed payment-velocity summaries with event time, explicit expiry and revisions (README T17).

Source: the JSON records a Flink job writes to Kafka (one value per line, as kcat prints them or as Flink's JSON format
writes them): account, windowEnd, count, revision, expiresAt. The job counts payments per account in 10-minute
event-time tumbling windows; a late event re-emits the window with the next revision.

Normalized: one record per summary as received: account, windowEnd, count, revision, expiresAt.
Effect: none (README: summaries are joined with graph proximity in a scoring service; nothing is written to the graph).
Outcome: the summaries the scoring service holds after consuming the stream: per (account, windowEnd) only the highest
revision (a revision replaces, never adds), older revisions arriving late are ignored, and summaries whose explicit
expiresAt is at or before the event-time watermark (the latest windowEnd seen) are dropped. All state is local: no
lookup per record.

Edge (README acceptance: "Use event time, explicit expiry and revisions for late events. Avoid remote lookups per
tick"): a late event produces revision 2 of a window (it replaces revision 1: count 3, not 5); a duplicate of
revision 1 arriving after it is ignored; a summary whose expiry has passed in event time is dropped although it
arrived last. Wall-clock time is never read.

Live (service): a Flink 1.20.3 session cluster (jobmanager + taskmanager). The SQL client runs live/velocity.sql, a
real Flink SQL event-time TUMBLE aggregation over the payment events in live/events.csv (with a watermark), writing
JSON to live/out; the adapter runs on Flink's output, which must equal expected/happy.json. In batch execution every
window is final, so the live output has revision 1 only: revisions for late events are shown by the edge fixture, not
by the live run.
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s)


def parse(raw: bytes) -> list[dict]:
    out = []
    for line in raw.decode().splitlines():
        if line.strip():
            v = json.loads(line)
            out.append({"account": v["account"], "windowEnd": v["windowEnd"], "count": int(v["count"]),
                        "revision": int(v["revision"]), "expiresAt": v["expiresAt"]})
    return out


def consume(records: list[dict]) -> dict:
    """The scoring service's local state after reading the records in arrival order."""
    state: dict[tuple[str, str], dict] = {}
    replaced, ignored = [], []
    for r in records:
        k = (r["account"], r["windowEnd"])
        cur = state.get(k)
        if cur is None:
            state[k] = r
        elif r["revision"] > cur["revision"]:
            replaced.append({"account": k[0], "windowEnd": k[1], "from": cur["revision"], "to": r["revision"]})
            state[k] = r
        else:
            ignored.append({"account": k[0], "windowEnd": k[1], "revision": r["revision"]})
    watermark = max((r["windowEnd"] for r in records), key=_t, default=None)
    expired = sorted([k[0], k[1]] for k, r in state.items() if _t(r["expiresAt"]) <= _t(watermark))
    served = sorted(({"account": k[0], "windowEnd": k[1], "count": r["count"], "revision": r["revision"]}
                     for k, r in state.items() if [k[0], k[1]] not in expired),
                    key=lambda x: (x["account"], x["windowEnd"]))
    return {"records": len(records), "watermark": watermark, "served": served, "revisionsApplied": replaced,
            "staleRevisionsIgnored": ignored, "expired": expired}


def exchange(raw: bytes, case: str) -> Exchange:
    records = parse(raw)
    normalized = sorted(records, key=lambda r: (r["account"], r["windowEnd"], r["revision"]))
    return Exchange(normalized=normalized, effect=None, outcome=consume(records))


def live_check(env) -> LiveResult:
    out = HERE / "live/out/summaries"
    if out.exists():
        shutil.rmtree(out)
    port = env.port("jobmanager", 8081)
    env.wait_for(lambda: env.http("GET", f"http://127.0.0.1:{port}/taskmanagers")[0] == 200
                 and json.loads(env.http("GET", f"http://127.0.0.1:{port}/taskmanagers")[1])["taskmanagers"], 120, 2)
    log = env.exec("jobmanager", "./bin/sql-client.sh", "-f", "/live/velocity.sql", timeout=300)
    parts = sorted(p for p in out.rglob("*") if p.is_file() and not p.name.startswith("."))
    if not parts:
        raise RuntimeError(f"Flink wrote no output; sql-client said: {log[-1500:]}")
    raw = b"".join(p.read_bytes() for p in parts)
    cfg = json.loads(env.http("GET", f"http://127.0.0.1:{port}/config")[1])
    jobs = json.loads(env.http("GET", f"http://127.0.0.1:{port}/jobs/overview")[1])["jobs"]
    # Flink writes the windows in no particular order; the stream order the service sees is by window end.
    lines = sorted(raw.decode().splitlines(), key=lambda x: (json.loads(x)["windowEnd"], json.loads(x)["account"]))
    return LiveResult(version=cfg["flink-version"], exchange=exchange(("\n".join(lines) + "\n").encode(), "happy"),
                      detail={"jobs": [{"name": j["name"][:80], "state": j["state"]} for j in jobs],
                              "outputFiles": len(parts), "records": len(lines)})


CONTRACT = Contract(
    id="T17",
    source_format="Kafka JSON values (one per line) written by a Flink 1.20 job: account, windowEnd, count, revision, "
                  "expiresAt",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.jsonl",
                "Three 10-minute event-time windows for two accounts (counts 3, 1 and 2), revision 1 each, expiring an "
                "hour after the window: all served."),
           Case("edge", "fixtures/edge.jsonl",
                "README acceptance: event time, explicit expiry and revisions for late events, no remote lookups. "
                "Revision 2 of T17-ACC-11's 09:10 window replaces revision 1 (count 3, not 5); a late duplicate of "
                "revision 1 is ignored; T17-ACC-12's summary expired at 09:00 in event time and is dropped although "
                "it arrived last. How the Flink job itself assigns revisions under allowed lateness is not run: the "
                "live check uses batch execution, where windows are final.")],
    exchange=exchange,
    live=Live(kind="service", version="1.20.3", check=live_check, compose="live/compose.yml",
              note="flink:1.20.3-scala_2.12-java17 session cluster; Flink SQL TUMBLE over live/events.csv via the SQL "
                   "client, filesystem JSON sink"),
    activation="Run the velocity job (live/velocity.sql, with a Kafka source and sink instead of the filesystem) "
               "against the payments topic; point the scoring service's consumer at the summaries topic and apply "
               "consume() to its records.",
    upstream="Apache Flink 1.20.3",
    license="Apache-2.0",
)
