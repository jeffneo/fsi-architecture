"""T05 Apache Kafka, flagship profile: topics, the Neo4j sink connector, publishing, the retry worker and the
alert worker. The connector runs the per-topic statements from graph/generated/sink.json, the same Cypher the local
replay runs, so both paths produce the same graph. An event with a data problem never fails the connector task: the
statement parks it as a SinkIssue node (retry for missing endpoints, quarantined otherwise) and `drain` works the
retries.

Commands:
  setup             create topics and (re)configure the cf-neo4j-sink connector
  publish --run R   publish R's ordered stream events (seed/out/R/events.jsonl) keyed per contracts/feeds.yaml
  drain             re-publish parked events with missing endpoints (bounded attempts); the rest stay quarantined
  alerts            consume payments.v1, wait until visible, decide, publish new alert candidates to alerts.v1
  latency --n 200   measure event-to-visible latency for synthetic payments in tenant L, run kafkalat
  status            connector and task state

Requires `make up PROFILE=flagship`. Usage: uv run --extra kafka python -m adapters.T05_kafka.kafka <command>
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from confluent_kafka import Consumer, Producer, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic

from graph.connection import _env_file, driver
from graph.sink import event_key, feeds
from graph.tools import run_tool
from services.alerts.evaluate import assess, raise_alert

ROOT = Path(__file__).resolve().parents[2]
BOOTSTRAP = "127.0.0.1:9094"
CONNECT = "http://127.0.0.1:8083"
CONNECTOR = "cf-neo4j-sink"
MAX_ATTEMPTS = 5
EVIDENCE = ROOT / "evidence/benchmarks"


def topics() -> dict[str, str]:
    """topic -> feed for every feed (stream and the T07 registry relay)."""
    return {f["topic"]: fid for fid, f in feeds()["feeds"].items() if f["transport"] in ("stream", "outbox")}


def all_topics() -> list[str]:
    return [*topics(), feeds()["outgoing"]["alerts"]["topic"], "cf-sink-dlq"]


def connector_config() -> dict:
    gen = json.loads((ROOT / "graph/generated/sink.json").read_text())
    pw = _env_file().get("NEO4J_PASSWORD", "")
    cfg = {
        "connector.class": "org.neo4j.connectors.kafka.sink.Neo4jConnector",
        "topics": ",".join(topics()),
        "key.converter": "org.apache.kafka.connect.storage.StringConverter",
        "value.converter": "org.apache.kafka.connect.json.JsonConverter",
        "value.converter.schemas.enable": "false",
        "neo4j.uri": "neo4j://neo4j:7687",
        "neo4j.database": "neo4j",
        "neo4j.authentication.type": "BASIC",
        "neo4j.authentication.basic.username": "neo4j",
        "neo4j.authentication.basic.password": pw,
        # Statements never throw on data problems: they park the event as a SinkIssue (graph/sink.py), because a Cypher
        # error is unrecoverable for the sink task (observed with 6.1.0: the task fails instead of using the DLQ).
        # errors.tolerance still covers converter failures (malformed JSON), which go to the DLQ topic.
        "errors.tolerance": "all",
        "errors.log.enable": "true",
        "errors.deadletterqueue.topic.name": "cf-sink-dlq",
        "errors.deadletterqueue.topic.replication.factor": "1",
        "errors.deadletterqueue.context.headers.enable": "true",
        "tasks.max": "1",
    }
    for topic, spec in gen["topics"].items():
        if topic in topics():
            cfg[f"neo4j.cypher.topic.{topic}"] = spec["statement"]
    return cfg


def _http(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(CONNECT + path, method=method, headers={"Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
    return json.loads(data) if data else {}


def setup(fresh: bool = False) -> dict:
    """Create topics and configure the connector. fresh: delete the connector and every topic first (local only),
    so no backlog from an earlier run is applied to a reset graph."""
    admin = AdminClient({"bootstrap.servers": BOOTSTRAP})
    if fresh:
        try:
            _http("DELETE", f"/connectors/{CONNECTOR}")
        except urllib.error.HTTPError:
            pass
        doomed = [t for t in all_topics() if t in admin.list_topics(timeout=10).topics]
        for _, fut in (admin.delete_topics(doomed).items() if doomed else []):
            fut.result()
        for _ in range(30):
            if not set(doomed) & set(admin.list_topics(timeout=10).topics):
                break
            time.sleep(0.5)
        time.sleep(1)
    existing = set(admin.list_topics(timeout=10).topics)
    new = [NewTopic(t, num_partitions=3 if t in topics() else 1, replication_factor=1)
           for t in all_topics() if t not in existing]
    for t, fut in admin.create_topics(new).items() if new else []:
        fut.result()
    _http("PUT", f"/connectors/{CONNECTOR}/config", connector_config())
    for _ in range(60):
        st = status()
        if st["connector"] == "RUNNING" and st["tasks"] and all(t == "RUNNING" for t in st["tasks"]):
            break
        time.sleep(1)
    return {"createdTopics": sorted(t.topic for t in new), "status": status()}


def status() -> dict:
    try:
        s = _http("GET", f"/connectors/{CONNECTOR}/status")
    except urllib.error.HTTPError:
        return {"connector": "ABSENT", "tasks": []}
    return {"connector": s["connector"]["state"], "tasks": [t["state"] for t in s["tasks"]],
            "trace": [t.get("trace", "")[:300] for t in s["tasks"] if t.get("trace")]}


def restart_tasks() -> None:
    _http("POST", f"/connectors/{CONNECTOR}/restart?includeTasks=true&onlyFailed=false")


def producer() -> Producer:
    return Producer({"bootstrap.servers": BOOTSTRAP, "acks": "all", "enable.idempotence": True, "linger.ms": 5})


def topic_for(table: str) -> str:
    for f in feeds()["feeds"].values():
        if table in f["tables"] and f["transport"] in ("stream", "outbox"):
            return f["topic"]
    raise KeyError(table)


def publish(events: list[dict], headers: dict[str, str] | None = None) -> int:
    p = producer()
    for ev in events:
        p.produce(topic_for(ev["table"]), key=event_key(ev["table"], ev), value=json.dumps(ev),
                  headers=list((headers or {}).items()))
    p.flush(30)
    return len(events)


def run_events(run: str) -> list[dict]:
    path = ROOT / "seed/out" / run / "events.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def lag(group: str = f"connect-{CONNECTOR}") -> int:
    c = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": group, "enable.auto.commit": False})
    try:
        total = 0
        md = c.list_topics(timeout=10)
        parts = [TopicPartition(t, p) for t in topics() if t in md.topics for p in md.topics[t].partitions]
        for tp in c.committed(parts, timeout=10):
            _, high = c.get_watermark_offsets(tp, timeout=10)
            total += high - max(tp.offset, 0)
        return total
    finally:
        c.close()


def wait_for_sink(timeout: float = 60) -> int:
    deadline = time.time() + timeout
    while time.time() < deadline:
        n = lag()
        if n == 0:
            return 0
        time.sleep(0.5)
    return lag()


def drain(timeout: float = 90, run: str | None = None) -> dict:
    """Out-of-order delivery: re-publish parked events whose endpoints were missing, with a bounded number of attempts;
    an event that keeps failing, or fails for any other reason, stays quarantined for a person."""
    out = {"republished": 0, "quarantined": 0, "resolved": 0}
    drv, db = driver(write=True)
    start = time.time()
    with drv, drv.session(database=db) as s:
        while time.time() - start < timeout:
            wait_for_sink()
            issues = [i for i in run_tool(s, "sink_issues", status="retry", limit=500) if run in (None, i["run"])]
            if not issues:
                break
            for i in issues:
                if i["attempts"] >= MAX_ATTEMPTS:
                    run_tool(s, "sink_issue_update", issueId=i["issueId"], status="quarantined", attempted=0)
                    continue
                ev = json.loads(i["payload"])
                publish([ev], headers={"cf-attempt": str(i["attempts"] + 1)})
                run_tool(s, "sink_issue_update", issueId=i["issueId"], status="retry", attempted=1)
                out["republished"] += 1
            time.sleep(min(0.2 * 2 ** min(i["attempts"] for i in issues), 3))
        for st in ("quarantined", "resolved"):
            out[st] = sum(run in (None, i["run"]) for i in run_tool(s, "sink_issues", status=st, limit=500))
    return out


def alerts(idle_seconds: float = 10, visible_timeout: float = 5, run: str | None = None) -> dict:
    """Alert worker: one decision per payment event, made once the payment is visible in the graph. If the graph does
    not show it in time, the existing decision path (direct lookup only) is published and flagged. With `run`, events of
    other runs are committed and skipped (a seed or test run does not wait on another run's backlog)."""
    c = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": "cf-alerts", "auto.offset.reset": "earliest",
                  "enable.auto.commit": False})
    c.subscribe([topic_for("payments")])
    p = producer()
    out_topic = feeds()["outgoing"]["alerts"]["topic"]
    stats = {"decisions": 0, "opened": 0, "alreadyOpen": 0, "timeouts": 0, "skipped": 0, "latencyMs": []}
    drv, db = driver(write=True)
    last = time.time()
    try:
        with drv, drv.session(database=db) as s:
            while time.time() - last < idle_seconds:
                msg = c.poll(0.5)
                if msg is None or msg.error():
                    continue
                last = time.time()
                ev = json.loads(msg.value())
                if run is not None and ev.get("run") != run:
                    stats["skipped"] += 1
                    c.commit(msg, asynchronous=False)
                    continue
                sent_ms = msg.timestamp()[1]
                seen = None
                deadline = time.time() + visible_timeout
                while time.time() < deadline:
                    if run_tool(s, "payment_as_of", tenant=ev["tenant"], paymentId=ev["id"],
                                asOf="9999-12-31T23:59:59Z"):
                        seen = time.time() * 1000
                        break
                    time.sleep(0.02)
                stats["decisions"] += 1
                if seen is None:
                    stats["timeouts"] += 1
                    p.produce(out_topic, key=f"{ev['tenant']}:{ev['id']}",
                              value=json.dumps({"paymentId": ev["id"], "graphTimeout": True,
                                                "decision": "existing decision path (direct lookup only)"}))
                else:
                    stats["latencyMs"].append(round(seen - sent_ms, 1))
                    a = assess(s, ev["tenant"], ev["id"])
                    res = raise_alert(s, ev["tenant"], a, source=ev["source"])
                    if res is not None and res["created"]:
                        stats["opened"] += 1
                        p.produce(out_topic, key=f"{ev['tenant']}:{ev['id']}",
                                  value=json.dumps({"alert": res, "paths": a["paths"],
                                                    "decisionAsOf": a["decisionAsOf"]}))
                    elif res is not None:
                        stats["alreadyOpen"] += 1
                c.commit(msg, asynchronous=False)
            p.flush(10)
    finally:
        c.close()
    return stats


def _pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, round(q * len(xs) + 0.5) - 1))]


def latency(n: int = 200, run: str = "kafkalat") -> dict:
    """Event-to-visible latency, one payment at a time, through Kafka and the connector into Neo4j."""
    base = {"tenant": "L", "source": "ledger", "version": 1, "effectiveTo": None, "run": run,
            "observedAt": "2026-06-01T00:00:00Z", "effectiveFrom": "2026-06-01T00:00:00Z"}
    publish([{"table": "accounts", **base, "sourceId": a, "id": a} for a in ("LA1", "LA2")])
    wait_for_sink()
    drv, db = driver()
    samples = []
    stamp = datetime.now(UTC).strftime("%H%M%S")
    with drv, drv.session(database=db) as s:
        for i in range(n):
            pid = f"LP{stamp}-{i}"
            ev = {"table": "payments", **base, "sourceId": pid, "id": pid, "eventId": f"LE{stamp}-{i}",
                  "type": "payment.posted", "amountMinor": 100, "currency": "USD", "payerId": "LA1",
                  "payeeId": "LA2", "prevVersion": None}
            t0 = time.perf_counter()
            publish([ev])
            while not s.run("MATCH (p:Payment {tenant: 'L', id: $id}) RETURN count(p) AS c", id=pid).single()["c"]:
                time.sleep(0.002)
            samples.append((time.perf_counter() - t0) * 1000)
    rep = {"measuredAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "n": n,
           "p50Ms": round(statistics.median(samples), 1), "p95Ms": round(_pct(samples, 0.95), 1),
           "p99Ms": round(_pct(samples, 0.99), 1), "maxMs": round(max(samples), 1),
           "conditions": {"profile": "flagship, single laptop, Docker", "kafka": "4.4.0 KRaft, 1 broker, 3 partitions",
                          "connector": "neo4j-kafka-connect 6.1.0, Cypher strategy, default batching, tasks 1",
                          "neo4j": "2026.11.0 enterprise", "load": "one event in flight at a time (no backlog)",
                          "measure": "producer send to a committed read seeing the node, polled every 2 ms"},
           "run": run, "tenant": "L"}
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "a-kafka-event-to-visible.json").write_text(json.dumps(rep, indent=2) + "\n")
    return rep


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["setup", "publish", "drain", "alerts", "latency", "status"])
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--fresh", action="store_true", help="setup: delete connector and topics first")
    a = ap.parse_args(argv)
    if a.command == "setup":
        rep = setup(a.fresh)
    elif a.command == "publish":
        rep = {"published": publish(run_events(a.run)), "lag": wait_for_sink()}
    elif a.command == "drain":
        rep = drain()
    elif a.command == "alerts":
        rep = alerts(run=a.run if a.run != "all" else None)
    elif a.command == "latency":
        rep = latency(a.n)
    else:
        rep = status()
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
