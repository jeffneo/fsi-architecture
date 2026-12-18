"""T21 Grafana: dashboard panels → which signal each one shows, and whether the dashboard separates healthy
infrastructure from stale business data (README T21).

Source: the Grafana dashboard JSON model (as exported, or as /api/dashboards/uid/<uid> returns it inside "dashboard").
Normalized: one record per panel query: panel id, title, panel type, query (PromQL expr), datasource uid, unit,
thresholds (the non-base steps' values, ascending) and the signal the query measures (infra, latency, errors,
freshness, other), classified from the metric names in the query, never from the title.
Effect: none (operational).
Acceptance (README: "Distinguish healthy infrastructure from stale business data"): the dashboard distinguishes only if
it has an infrastructure panel and a freshness panel with a threshold. A panel whose title promises freshness but
whose query measures infrastructure (up, Neo4j process metrics) is reported as misleading; a freshness panel without a
threshold cannot alert and is reported too. Design question ("slow reads vs slow ingestion"): latency and freshness are
separate signals in the outcome.

Live: a real Grafana (13.4.0) imports the happy dashboard through POST /api/dashboards/db and returns it from
GET /api/dashboards/uid/<uid>; the adapter must produce expected/happy.json from Grafana's copy.
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
ADMIN = ("cf-admin", "cf-live-only-1f6c")  # the dummy admin of the loopback-only live container (compose.yml)
FRESH = re.compile(r"(lag_seconds|watermark|freshness|data_age)")
ERRORS = re.compile(r"(error|fail)")
LATENCY = re.compile(r"(latency|duration)")
INFRA = re.compile(r"(^|[^a-zA-Z0-9_:])(up|neo4j_dbms_\w+|neo4j_database_\w+|node_\w+|process_\w+)\b")
CLAIMS_FRESH = re.compile(r"(fresh|stale|lag|data age)", re.IGNORECASE)


def signal(expr: str) -> str:
    if FRESH.search(expr):
        return "freshness"
    if ERRORS.search(expr):
        return "errors"
    if LATENCY.search(expr):
        return "latency"
    if INFRA.search(expr):
        return "infra"
    return "other"


def parse(raw: bytes) -> tuple[dict, list[dict]]:
    doc = json.loads(raw)
    dash = doc.get("dashboard", doc)
    out = []

    def panels(items):
        for p in items or []:
            yield p
            yield from panels(p.get("panels"))  # rows keep their collapsed panels inside

    for p in panels(dash.get("panels")):
        defaults = p.get("fieldConfig", {}).get("defaults", {})
        steps = defaults.get("thresholds", {}).get("steps", [])
        for t in p.get("targets", []):
            if "expr" not in t:
                continue
            ds = t.get("datasource") or p.get("datasource") or {}
            out.append({"panel": p["id"], "title": p.get("title", ""), "type": p.get("type", ""),
                        "query": t["expr"], "datasource": ds.get("uid"), "unit": defaults.get("unit"),
                        "thresholds": sorted(s["value"] for s in steps if s.get("value") is not None),
                        "signal": signal(t["expr"])})
    out.sort(key=lambda r: (r["panel"], r["query"]))
    return {"uid": dash.get("uid"), "title": dash.get("title")}, out


def exchange(raw: bytes, case: str) -> Exchange:
    meta, recs = parse(raw)
    misleading = [{"panel": r["panel"], "title": r["title"], "measures": r["signal"]} for r in recs
                  if CLAIMS_FRESH.search(r["title"]) and r["signal"] != "freshness"]
    no_threshold = [{"panel": r["panel"], "title": r["title"]} for r in recs
                    if r["signal"] == "freshness" and not r["thresholds"]]
    by_signal: dict[str, list[int]] = {}
    for r in recs:
        by_signal.setdefault(r["signal"], []).append(r["panel"])
    alerting_fresh = [r["panel"] for r in recs if r["signal"] == "freshness" and r["thresholds"]]
    outcome = {"dashboard": meta, "panels": len({r["panel"] for r in recs}),
               "bySignal": {k: sorted(v) for k, v in sorted(by_signal.items())},
               "misleadingPanels": misleading, "freshnessWithoutThreshold": no_threshold,
               "separatesReadsFromIngestion": "latency" in by_signal and bool(alerting_fresh),
               "distinguishesStaleData": "infra" in by_signal and bool(alerting_fresh)}
    return Exchange(normalized=recs, effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    port = env.port("grafana", 3000)
    base = f"http://127.0.0.1:{port}"
    auth = {"Authorization": "Basic " + base64.b64encode(":".join(ADMIN).encode()).decode()}
    env.wait_for(lambda: env.http("GET", f"{base}/api/health")[0] == 200, 120)
    dash = json.loads((HERE / "fixtures/happy.dashboard.json").read_bytes())
    status, body = env.http("POST", f"{base}/api/dashboards/db",
                            {"dashboard": {**dash, "id": None}, "overwrite": True}, headers=auth)
    if status != 200:
        raise RuntimeError(f"Grafana refused the dashboard: HTTP {status} {body[:300]!r}")
    status, raw = env.http("GET", f"{base}/api/dashboards/uid/{dash['uid']}", headers=auth)
    if status != 200:
        raise RuntimeError(f"Grafana did not return the dashboard: HTTP {status} {raw[:300]!r}")
    _, health = env.http("GET", f"{base}/api/health")
    returned = json.loads(raw)["dashboard"]
    return LiveResult(version=json.loads(health)["version"], exchange=exchange(raw, "happy"),
                      detail={"uid": dash["uid"], "schemaVersionSent": dash["schemaVersion"],
                              "schemaVersionReturned": returned.get("schemaVersion"),
                              "versionReturned": returned.get("version")})


CONTRACT = Contract(
    id="T21",
    source_format="Grafana dashboard JSON model (schemaVersion 41) and the /api/dashboards/uid response",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.dashboard.json",
                "Four panels over Prometheus: database connections (infra), query latency p99 with thresholds, feed "
                "lag with a 900 s threshold (freshness) and API failures: the dashboard separates slow reads from "
                "slow ingestion and healthy infrastructure from stale data."),
           Case("edge", "fixtures/edge.dashboard.json",
                "README acceptance: the 'Data freshness' panel actually queries up{job=\"neo4j\"} (infrastructure) "
                "and the real lag panel has no threshold, so the dashboard cannot tell healthy infrastructure from "
                "stale business data; both problems are reported.")],
    exchange=exchange,
    live=Live(kind="service", version="13.4.0", check=live_check, compose="live/compose.yml",
              note="grafana/grafana:13.4.0; dashboard imported via POST /api/dashboards/db and read back by uid"),
    activation="Export dashboards from Grafana (GET /api/dashboards/uid/<uid> or the JSON model) and run the "
               "adapter in CI on every dashboard change; it needs read access only.",
    upstream="Grafana 13.4.0; dashboard JSON schemaVersion 41",
    license="AGPL-3.0-only (Grafana OSS)",
)
