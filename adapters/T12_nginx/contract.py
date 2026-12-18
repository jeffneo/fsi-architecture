"""T12 NGINX: HTTP requests with caseId and correlationId → JSON access log paths (README T12).

Source: NGINX's JSON access log (`log_format ... escape=json`, live/nginx.conf) for the investigation portal: method,
URI, arguments, status, body length, bytes sent, request time, the X-Correlation-Id and X-Portal-User headers, the
upstream address and $limit_req_status.
Normalized: one record per request: correlationId, caseId (query argument or path segment), method, route (the URI
with case ids templated), status, bodyBytes, portalUser, upstream, limit. Timestamps and request times are left out
of the record (they are measurements, not facts of the request); slow requests are reported in the outcome.
Effect: operational only. Outcome: status counts; per-route load (requests, rate-limited or oversized rejections,
upstream errors, slow requests): the README design question "which queries exhaust the shared portal?"; Bolt exposure (any
request NGINX passed to a Bolt port: an HTTP proxy does not implement driver routing, so Bolt must stay private);
blocked attempts on the private database paths; requests without a correlation id.

Live (service): NGINX 1.30.9 with live/nginx.conf; the check replays the happy fixture's requests (same method, URI,
headers and body size, same order, so the same rate-limit and body-size decisions) and runs the adapter on the access
log NGINX writes.
"""

from __future__ import annotations

import json
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
SLOW_SECONDS = 5.0
BOLT_PORTS = {"7687"}
PRIVATE_PREFIXES = ("/db/",)


def _route(uri: str) -> tuple[str, str | None]:
    parts, case_id = uri.split("/"), None
    for i in range(1, len(parts)):
        if parts[i - 1] == "cases" and parts[i] and parts[i] != "search":
            case_id, parts[i] = parts[i], "{caseId}"
    return "/".join(parts), case_id


def parse(raw: bytes) -> list[dict]:
    return [json.loads(line) for line in raw.decode().splitlines() if line.strip()]


def exchange(raw: bytes, case: str) -> Exchange:
    lines = parse(raw)
    normalized, by_status, routes = [], {}, {}
    rate_limited, too_large, slow, bolt, blocked = {}, {}, [], [], []
    for x in lines:
        route, seg_case = _route(x["uri"])
        rec = {"correlationId": x["correlationId"] or None, "caseId": x["caseId"] or seg_case,
               "method": x["method"], "route": route, "status": x["status"],
               "bodyBytes": int(x["contentLength"] or 0), "portalUser": x["portalUser"] or None,
               "upstream": x["upstream"] or None, "limit": x["limitReq"] or None}
        normalized.append(rec)
        by_status[str(x["status"])] = by_status.get(str(x["status"]), 0) + 1
        r = routes.setdefault(route, {"route": route, "requests": 0, "rejected": 0, "upstreamErrors": 0, "slow": 0})
        r["requests"] += 1
        if x["status"] in (429, 413):
            r["rejected"] += 1
            bucket = rate_limited if x["status"] == 429 else too_large
            k = (rec["portalUser"], route)
            bucket[k] = bucket.get(k, 0) + 1
        if x["status"] >= 500:
            r["upstreamErrors"] += 1
        if x["status"] != 101 and float(x["requestTime"]) >= SLOW_SECONDS:
            r["slow"] += 1
            slow.append(rec["correlationId"] or f"(none) {x['uri']}")
        if any(u.strip().rsplit(":", 1)[-1] in BOLT_PORTS for u in (x["upstream"] or "").split(",") if u.strip()):
            bolt.append({"uri": x["uri"], "upstream": x["upstream"], "status": x["status"]})
        if x["uri"].startswith(PRIVATE_PREFIXES) and x["status"] == 403:
            blocked.append(x["uri"])
    normalized.sort(key=lambda r: (r["correlationId"] or "", r["route"], r["status"]))
    load = sorted(routes.values(), key=lambda r: (-(r["rejected"] + r["upstreamErrors"] + r["slow"]),
                                                  -r["requests"], r["route"]))
    outcome = {
        "requests": len(lines), "byStatus": dict(sorted(by_status.items())), "routeLoad": load,
        "rateLimited": [{"portalUser": u, "route": rt, "count": n} for (u, rt), n in sorted(rate_limited.items())],
        "tooLarge": [{"portalUser": u, "route": rt, "count": n} for (u, rt), n in sorted(too_large.items())],
        "slowRequests": sorted(slow), "boltExposure": bolt, "blockedDatabaseAccess": sorted(blocked),
        "missingCorrelationId": sum(1 for r in normalized if not r["correlationId"]),
    }
    return Exchange(normalized=normalized, effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    port = env.port("nginx", 8080)
    for x in parse((HERE / "fixtures/happy.access.jsonl").read_bytes()):
        url = f"http://127.0.0.1:{port}{x['uri']}" + (f"?{x['args']}" if x["args"] else "")
        n = int(x["contentLength"] or 0)
        status, _ = env.http(x["method"], url, b"x" * n if n else None,
                             headers={"X-Portal-User": x["portalUser"], "X-Correlation-Id": x["correlationId"],
                                      "Content-Type": "application/json"})
        if status != x["status"]:
            raise RuntimeError(f"{x['correlationId']}: NGINX answered {status}, the fixture recorded {x['status']}")
    log = env.exec("nginx", "cat", "/var/log/nginx/cases.json")
    version = env.exec("nginx", "sh", "-c", "nginx -v 2>&1")  # nginx -v prints to stderr
    return LiveResult(version=version.strip().split("/")[-1], exchange=exchange(log.encode(), "happy"),
                      detail={"logLines": len(log.splitlines())})


CONTRACT = Contract(
    id="T12",
    source_format="NGINX JSON access log (log_format escape=json) with correlation, portal user, upstream and "
                  "limit_req status",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.access.jsonl",
                "Captured from NGINX 1.30.9 with live/nginx.conf: portal user u1's third burst request passes and the "
                "next two are rate limited (429); an 8 KiB search body is refused (413); the case path route carries "
                "the load."),
           Case("edge", "fixtures/edge.access.jsonl",
                "README acceptance (keep Bolt private; an HTTP proxy does not do driver routing): a misconfigured "
                "/browser/ location upgraded a connection to a Bolt port (reported as Bolt exposure); the /db/ "
                "transaction endpoint is refused with 403; the depth-6 path query is slow, times out upstream (502) "
                "and is rate limited: the route that exhausts the portal; one request lacks a correlation id.")],
    exchange=exchange,
    live=Live(kind="service", version="1.30.9", check=live_check, compose="live/compose.yml", compare="exact",
              note="nginx:1.30.9-alpine with live/nginx.conf; replays the happy requests, reads the JSON access log"),
    activation="Add the `cases` log_format and access_log from live/nginx.conf to the portal's server block and "
               "ship the JSON log (file or syslog) to the adapter; keep Bolt on a private network path, never behind "
               "an HTTP location.",
    upstream="NGINX 1.30.9",
    license="BSD-2-Clause",
)
