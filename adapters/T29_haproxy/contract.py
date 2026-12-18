"""T29 HAProxy: replica health JSON (replica, ready, snapshot) and HAProxy's view of it (README T29).

Source: what a collector reads at one moment: HAProxy's statistics as typed JSON (`/stats;json`, the same objects as
`show stat json`, with `stats show-legends` so server addresses are included) and each graph API replica's readiness
JSON (`GET /ready` → replica, ready, snapshot, txId) with its HTTP status.
Normalized: one record per backend server: backend, server, address, mode, HAProxy status and check result, and the
replica's own readiness, snapshot time and lag behind the newest replica snapshot.
Effect: operational only. Outcome: the README design question "do health checks detect outdated replicas?": replicas
HAProxy keeps UP although their snapshot lags (outdated but routed), not-ready replicas it took out, replicas whose
readiness could not be read; and the acceptance check: database members (Bolt, mode tcp) balanced by HAProxy instead
of driver-aware routing, and write backends (named *_write) with retries or redispatches (unsafe HTTP writes retried).

Live (service): HAProxy 3.2.29 with live/haproxy.cfg, whose replica readiness endpoints are stubbed in the same
process; the check reads /stats;json and the stubs' readiness JSON, and the adapter must give expected/happy.json.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
MAX_LAG_SECONDS = 300
BOLT_PORTS = {"7687"}


def _rows(stats: list) -> list[dict]:
    return [{x["field"]["name"]: x["value"].get("value") for x in row} | {"objType": row[0]["objType"]}
            for row in stats if row]


def exchange(raw: bytes, case: str) -> Exchange:
    doc = json.loads(raw)
    health = {h["address"]: h for h in doc["health"]}
    snaps = [datetime.fromisoformat(h["body"]["snapshot"]) for h in doc["health"] if h.get("body")]
    newest = max(snaps) if snaps else None
    normalized, write_retries = [], []
    for r in _rows(doc["stats"]):
        if r["objType"] == "Backend" and r["pxname"].endswith("_write") and ((r.get("wretr") or 0)
                                                                              or (r.get("wredis") or 0)):
            write_retries.append({"backend": r["pxname"], "retries": r.get("wretr") or 0,
                                  "redispatches": r.get("wredis") or 0})
        if r["objType"] != "Server":
            continue
        body = (health.get(r.get("addr")) or {}).get("body")
        snap = datetime.fromisoformat(body["snapshot"]) if body else None
        normalized.append({
            "backend": r["pxname"], "server": r["svname"], "address": r.get("addr"), "mode": r.get("mode"),
            "status": r["status"], "checkStatus": r.get("check_status"), "checkCode": r.get("check_code"),
            "replica": body["replica"] if body else None, "ready": body["ready"] if body else None,
            "snapshot": body["snapshot"] if body else None,
            "lagSeconds": int((newest - snap).total_seconds()) if snap else None})
    normalized.sort(key=lambda s: (s["backend"], s["server"]))

    def name(s):
        return f"{s['backend']}/{s['server']}"
    outcome = {
        "collectedAt": doc["collectedAt"], "servers": len(normalized),
        "up": sum(s["status"] == "UP" for s in normalized), "down": sum(s["status"] == "DOWN" for s in normalized),
        "outdatedButUp": [name(s) for s in normalized if s["status"] == "UP" and (s["lagSeconds"] or 0)
                          > MAX_LAG_SECONDS],
        "notReadyButUp": [name(s) for s in normalized if s["status"] == "UP" and s["ready"] is False],
        "notReadyTakenOut": [name(s) for s in normalized if s["status"] != "UP" and s["ready"] is False],
        "readinessUnknown": [name(s) for s in normalized if s["ready"] is None and s["mode"] == "http"],
        "databaseMembersBehindProxy": [name(s) for s in normalized if s["mode"] == "tcp" and (s["address"] or "")
                                       .rsplit(":", 1)[-1] in BOLT_PORTS],
        "unsafeWriteRetries": sorted(write_retries, key=lambda w: w["backend"]),
    }
    return Exchange(normalized=normalized, effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    fixture = json.loads((HERE / "fixtures/happy.stats.json").read_text())
    port = env.port("haproxy", 8404)

    def settled():  # the first checks have run: every checked server reports a check result
        _, b = env.http("GET", f"http://127.0.0.1:{port}/stats;json")
        rows = _rows(json.loads(b))
        servers = [r for r in rows if r["objType"] == "Server"]
        return b if servers and all(r.get("check_status") for r in servers) else None

    stats = json.loads(env.wait_for(settled, 30))
    health = []
    for h in fixture["health"]:
        port_ = h["address"].rsplit(":", 1)[1]
        raw = env.exec("haproxy", "sh", "-c", f"printf 'GET /ready HTTP/1.0\\r\\n\\r\\n' | nc 127.0.0.1 {port_}")
        head, _, body = raw.replace("\r\n", "\n").partition("\n\n")
        health.append({"address": h["address"], "status": int(head.split()[1]), "body": json.loads(body)})
    doc = {"collectedAt": fixture["collectedAt"], "stats": stats, "health": health}
    version = env.exec("haproxy", "haproxy", "-v").split()[2].split("-")[0]
    return LiveResult(version=version, exchange=exchange(json.dumps(doc).encode(), "happy"),
                      detail={"statsObjects": len(stats)})


CONTRACT = Contract(
    id="T29",
    source_format="HAProxy typed statistics JSON (/stats;json, show-legends) plus each replica's readiness JSON "
                  "(replica, ready, snapshot, txId)",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.stats.json",
                "Captured from HAProxy 3.2.29 with live/haproxy.cfg: the not-ready replica api-2 fails its check and "
                "is taken out, but api-3 answers ready with a snapshot an hour behind and stays UP: the health check "
                "does not detect the outdated replica."),
           Case("edge", "fixtures/edge.stats.json",
                "README acceptance (driver-aware routing for database members; no retried unsafe writes), edited "
                "from the capture: a graph_bolt backend balances a Neo4j core member on 7687 in tcp mode, the "
                "graph_api_write backend shows retries and a redispatch, and api-2's readiness could not be read.")],
    exchange=exchange,
    live=Live(kind="service", version="3.2.29", check=live_check, compose="live/compose.yml", compare="exact",
              note="haproxy:3.2.29-alpine with live/haproxy.cfg; /stats;json plus the stubbed replicas' /ready"),
    activation="Enable a stats frontend with `stats show-legends` (or the runtime API's show stat json) on the "
               "graph API balancer, name write backends *_write, and have the collector read /stats;json and each "
               "server address's /ready in the same pass.",
    upstream="HAProxy 3.2.29 (LTS)",
    license="GPL-2.0-or-later (with LGPL-2.1 headers)",
)
