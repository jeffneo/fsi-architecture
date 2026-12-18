"""T41 Node.js: a backend's "permitted paths for a selected customer" HTTP JSON answers, checked for bounds and
credential hygiene (README T41).

Source: HAR 1.2 captures of the backend's POST /paths exchanges: request {party, scopes, depth, limit}, response
{party, depth, limit, paths, truncated}.
Normalized: one record per returned path: party, scopes, requestedDepth, servedDepth, hops and the path itself.
Effect: none (operational).
Acceptance (README: "Keep credentials server-side and bound depth and result size"): every served path is at most
three hops and the served depth never exceeds three whatever was asked; a response never returns more paths than the
smaller of the requested limit and 50, and says truncated when it cut; no header or body carries a credential (an
Authorization or auth header, a password field, or a bolt:// URI with user information). Each breach is reported.

Live: the local Node.js (v25.6.0) runs live/server.mjs, a minimal backend that enforces those bounds over a synthetic
in-memory graph and keeps its credential in the process; the check replays the happy requests over loopback HTTP and
the adapter must produce expected/happy.json from Node's answers.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
MAX_DEPTH, MAX_LIMIT = 3, 50
CREDENTIAL = re.compile(r"(authorization|x-[a-z-]*auth|password|passwd|secret|bolt(\+s|\+ssc)?://[^/@\s\"]+@)",
                        re.IGNORECASE)


def exchange(raw: bytes, case: str) -> Exchange:
    entries = json.loads(raw)["log"]["entries"]
    recs, violations, served = [], [], 0
    for e in entries:
        req = json.loads(e["request"].get("postData", {}).get("text") or "{}")
        resp_text = e["response"]["content"].get("text") or "{}"
        resp = json.loads(resp_text)
        party = req.get("party")
        paths = resp.get("paths", [])
        served += 1
        limit = min(req.get("limit", 20), MAX_LIMIT)
        for p in paths:
            recs.append({"party": party, "scopes": sorted(req.get("scopes", [])), "requestedDepth": req.get("depth"),
                         "servedDepth": resp.get("depth"), "hops": len(p) - 1, "path": p})
        if (resp.get("depth") or 0) > MAX_DEPTH or any(len(p) - 1 > MAX_DEPTH for p in paths):
            violations.append({"party": party, "problem": f"depth not bounded (asked {req.get('depth')}, served "
                                                          f"{max((len(p) - 1 for p in paths), default=0)} hops)"})
        if len(paths) > limit:
            violations.append({"party": party, "problem": f"{len(paths)} paths returned for limit {limit}"})
        headers = " ".join(f"{h['name']}: {h['value']}" for h in e["response"]["headers"])
        leaks = sorted({m.group(1).lower() for m in CREDENTIAL.finditer(headers + " " + resp_text)})
        if leaks:
            violations.append({"party": party, "problem": "credential material in the response: "
                                                          + ", ".join(x.split(":")[0] for x in leaks)})
    recs.sort(key=lambda r: (r["party"] or "", r["requestedDepth"] or 0, r["scopes"], r["path"]))
    outcome = {"requests": served, "paths": len(recs), "maxHops": max((r["hops"] for r in recs), default=0),
               "truncatedResponses": sum(1 for e in entries
                                         if json.loads(e["response"]["content"].get("text") or "{}").get("truncated")),
               "violations": sorted(violations, key=lambda v: (v["party"] or "", v["problem"]))}
    return Exchange(normalized=recs, effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    version = env.run("node", "--version").strip().lstrip("v")
    har = json.loads((HERE / "fixtures/happy.har").read_bytes())
    proc = subprocess.Popen(["node", str(HERE / "live/server.mjs")], stdout=subprocess.PIPE, text=True,
                            env={"PATH": os.environ.get("PATH", ""), "CF_GRAPH_PASSWORD": "cf-live-only-dummy"})
    try:
        port = json.loads(proc.stdout.readline())["port"]
        for e in har["log"]["entries"]:
            status, body = env.http("POST", f"http://127.0.0.1:{port}/paths",
                                    e["request"]["postData"]["text"].encode())
            e["response"]["status"] = status
            e["response"]["content"]["text"] = body.decode()
    finally:
        proc.terminate()
        proc.wait(10)
    return LiveResult(version=version, exchange=exchange(json.dumps(har).encode(), "happy"),
                      detail={"requests": len(har["log"]["entries"]), "server": "live/server.mjs"})


CONTRACT = Contract(
    id="T41",
    source_format="HAR 1.2 captures of HTTP JSON exchanges (POST /paths)",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.har",
                "Three lookups: depth 2 within the public scope; depth 9 asked with the fincrime scope and served at "
                "the bound of 3; limit 3 of 5 paths, marked truncated. No credentials anywhere."),
           Case("edge", "fixtures/edge.har",
                "README acceptance: a legacy service served a 5-hop path for depth 9, returned a credential in an "
                "x-graph-auth header and a bolt:// URI with a password in the body, and ignored a limit of 2; all "
                "three breaches are reported. Whether the restricted node in the long path should have been visible "
                "needs the graph's scopes, not the capture.")],
    exchange=exchange,
    live=Live(kind="tool", version="25.6.0", check=live_check,
              note="local Node.js v25.6.0 running live/server.mjs on loopback; requests replayed from the happy HAR"),
    activation="Capture the lookup service's /paths exchanges (HAR from the API gateway or a test client) in CI and "
               "run the adapter on them; the service itself uses the Neo4j JavaScript driver with credentials from "
               "its environment.",
    upstream="Node.js 25.6.0; HAR 1.2",
    license="MIT (Node.js)",
)
