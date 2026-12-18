"""T20 Prometheus: database metrics beside ingestion lag, with label hygiene (README T20).

Source: Prometheus text exposition format 0.0.4 (a scrape of the Neo4j Enterprise metrics endpoint and the ingestion
lag exporter); the live check reads the same series back from the Prometheus HTTP API (instant query JSON).
Normalized: one record per accepted series: metric, labels (sorted; Prometheus' own job/instance target labels are
dropped), value, timestamp (milliseconds, null when the exposition gives none).
Effect: none (operational). The outcome is what an operator would see: database health, stale feeds, missing metric
names and rejected series.
Acceptance (README: "Check edition and metric names. Keep customer identifiers out of labels."): the Enterprise metric
names the dashboards rely on must all be present (Community has no Prometheus endpoint; a renamed prefix fails the
same way); a series whose labels carry a customer, party or account identifier is rejected whole, never ingested with
the label stripped (two series could then collide), and counted. Design question ("Can a healthy database hide a stalled
feed?"): the outcome flags a stalled feed while the database looks healthy.

Live: a real Prometheus (v3.17.0) scrapes the happy fixture from an nginx static target; the adapter reads the series
back through /api/v1/query and must produce expected/happy.json.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
REQUIRED = ("neo4j_dbms_bolt_connections_running", "neo4j_dbms_page_cache_hit_ratio",
            "neo4j_database_neo4j_transaction_committed_total")
IDENT_LABELS = {"account", "account_id", "customer", "customer_id", "party", "party_id", "client", "client_id",
                "iban", "user", "user_id"}
IDENT_VALUE = re.compile(r"^(AC|PA|CU|CL)-\d+$")
TARGET_LABELS = {"job", "instance"}
STALE_SECONDS = 900
_LINE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{(.*)\})?\s+(\S+)(?:\s+(-?\d+))?\s*$')
_LABEL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"')


def parse_text(raw: bytes) -> list[dict]:
    """Prometheus text exposition → raw series (no filtering)."""
    out = []
    for line in raw.decode().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = _LINE.match(line)
        if not m:
            raise ValueError(f"not a Prometheus sample line: {line!r}")
        labels = {k: bytes(v, "utf-8").decode("unicode_escape") for k, v in _LABEL.findall(m.group(2) or "")}
        out.append({"metric": m.group(1), "labels": labels, "value": float(m.group(3)),
                    "timestamp": int(m.group(4)) if m.group(4) else None})
    return out


def parse_query_api(raw: bytes) -> list[dict]:
    """Prometheus HTTP API instant-query JSON (resultType vector) → raw series; the evaluation time is not a sample
    timestamp, so timestamp is null."""
    doc = json.loads(raw)
    if doc.get("status") != "success" or doc["data"]["resultType"] != "vector":
        raise ValueError(f"unexpected Prometheus API answer: {str(doc)[:200]}")
    out = []
    for r in doc["data"]["result"]:
        labels = dict(r["metric"])
        name = labels.pop("__name__")
        out.append({"metric": name, "labels": labels, "value": float(r["value"][1]), "timestamp": None})
    return out


def identifier_labels(labels: dict) -> list[str]:
    return sorted(k for k, v in labels.items() if k in IDENT_LABELS or IDENT_VALUE.match(v))


def evaluate(series: list[dict]) -> Exchange:
    accepted, rejected = [], []
    for s in series:
        labels = {k: v for k, v in sorted(s["labels"].items()) if k not in TARGET_LABELS}
        bad = identifier_labels(labels)
        if bad:
            rejected.append({"metric": s["metric"], "labels": bad, "reason": "customer identifier in labels"})
            continue
        accepted.append({"metric": s["metric"], "labels": labels, "value": s["value"], "timestamp": s["timestamp"]})
    accepted.sort(key=lambda r: (r["metric"], json.dumps(r["labels"], sort_keys=True)))
    rejected.sort(key=lambda r: (r["metric"], r["labels"]))
    names = {r["metric"] for r in accepted}
    value = {r["metric"]: r["value"] for r in accepted if not r["labels"]}
    db_healthy = all(n in names for n in ("neo4j_dbms_bolt_connections_running",
                                          "neo4j_database_neo4j_transaction_committed_total")) \
        and value.get("neo4j_dbms_bolt_connections_running", 0) > 0
    stale = [{"feed": r["labels"].get("feed"), "lagSeconds": r["value"]} for r in accepted
             if r["metric"] == "cf_feed_lag_seconds" and r["value"] > STALE_SECONDS]
    missing = [n for n in REQUIRED if n not in names]
    outcome = {"series": len(accepted), "rejected": rejected, "missingRequired": missing,
               "editionCheck": "enterprise metrics present" if not missing else "incomplete: required metric names "
                                                                                 "missing (edition or prefix)",
               "databaseHealthy": db_healthy, "staleFeeds": stale, "hiddenStall": db_healthy and bool(stale)}
    return Exchange(normalized=accepted, effect=None, outcome=outcome)


def exchange(raw: bytes, case: str) -> Exchange:
    return evaluate(parse_query_api(raw) if raw.lstrip().startswith(b"{") else parse_text(raw))


def live_check(env) -> LiveResult:
    port = env.port("prometheus", 9090)
    base = f"http://127.0.0.1:{port}"
    env.wait_for(lambda: env.http("GET", f"{base}/-/ready")[0] == 200, 90)
    want = len(parse_text((HERE / "fixtures/happy.prom").read_bytes()))
    q = urllib.parse.quote('{job="fixture",__name__!~"up|scrape_.*"}')

    def scraped():
        status, body = env.http("GET", f"{base}/api/v1/query?query={q}")
        return body if status == 200 and len(json.loads(body)["data"]["result"]) >= want else None

    raw = env.wait_for(scraped, 60)
    _, info = env.http("GET", f"{base}/api/v1/status/buildinfo")
    version = json.loads(info)["data"]["version"]
    return LiveResult(version=version, exchange=exchange(raw, "happy"),
                      detail={"query": '{job="fixture",__name__!~"up|scrape_.*"}', "seriesReturned": want,
                              "target": "nginx serving fixtures/happy.prom"})


CONTRACT = Contract(
    id="T20",
    source_format="Prometheus text exposition format 0.0.4; Prometheus HTTP API v1 instant-query JSON",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.prom",
                "A scrape with the Enterprise database metrics, query latency and three feed lags under 15 minutes: "
                "every required metric name is present, nothing is rejected, no stale feed."),
           Case("edge", "fixtures/edge.prom",
                "README acceptance: a required Enterprise metric name is missing (edition or prefix check fails); two "
                "series carrying an account id, a customer name and a party id in labels are rejected and counted; "
                "the payments feed is six hours behind while the database looks healthy (a hidden stall).")],
    exchange=exchange,
    live=Live(kind="service", version="3.17.0", check=live_check, compose="live/compose.yml",
              note="prom/prometheus:v3.17.0 scraping nginx:1.30.9-alpine serving the happy fixture; read back with "
                   "/api/v1/query"),
    activation="Enable Neo4j Enterprise metrics (server.metrics.prometheus.enabled=true) and the ingestion lag "
               "exporter, scrape both from Prometheus, and run the adapter on /api/v1/query answers or on scrapes. "
               "Drop identifier labels at the exporter; the adapter rejects any that get through.",
    upstream="Prometheus 3.17.0; text exposition 0.0.4; Neo4j 2026.x metric names",
    license="Apache-2.0",
)
