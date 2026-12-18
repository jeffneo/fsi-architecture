"""T42 TypeScript: typed GraphQL issuer responses (issuer, parents, claims), checked for graph integer safety and query
complexity (README T42).

Source: HAR 1.2 captures of the investigation API's GraphQL-over-HTTP exchanges (request {query, variables}, response
{data}); the narrow response types are live/types.ts.
Normalized: one record per issuer answered: issuer, name, parent ids, claims (id, amount as a decimal string,
currency), the query's selection depth and field count, and whether the response is accepted.
Effect: none (operational).
Acceptance (README: "Validate graph integers and enforce query complexity limits"): an amount must arrive as a GraphQL
Int (a safe JS number) or a BigInt decimal string; a raw driver Integer object {low, high} or a JSON number beyond
2^53 - 1 (which JavaScript silently rounds) rejects the response. A query nested deeper than 3 selection levels or
selecting more than 30 fields exceeds the complexity limit and is rejected whatever it returned.

Live: the pinned TypeScript compiler (typescript 7.1.2, npm ci in live/) type-checks each happy response, written as
a typed constant against live/types.ts in strict mode; Node then runs the emitted JavaScript, which prints the value
back, and the adapter must produce expected/happy.json from that output.
"""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
MAX_DEPTH, MAX_FIELDS = 3, 30
SAFE = 2**53 - 1


def complexity(query: str) -> tuple[int, int]:
    body = query[query.index("{") + 1:query.rindex("}")]
    body = re.sub(r"\([^)]*\)", "", body)
    depth = best = 0
    for ch in body:
        if ch == "{":
            depth += 1
            best = max(best, depth)
        elif ch == "}":
            depth -= 1
    return best, len(re.findall(r"[A-Za-z_]\w*", body))


def amount(v) -> tuple[str | None, str | None]:
    if isinstance(v, bool) or v is None:
        return None, "not an integer"
    if isinstance(v, dict) and set(v) == {"low", "high"}:
        return str((v["high"] << 32) + (v["low"] & 0xFFFFFFFF)), "raw driver Integer {low, high}"
    if isinstance(v, int):
        return str(v), None if abs(v) <= SAFE else "number beyond 2^53-1 (rounded by JavaScript)"
    if isinstance(v, str) and re.fullmatch(r"-?\d+", v):
        return v, None
    return None, "not an integer"


def exchange(raw: bytes, case: str) -> Exchange:
    recs, rejected = [], []
    for e in json.loads(raw)["log"]["entries"]:
        req = json.loads(e["request"]["postData"]["text"])
        issuer = (json.loads(e["response"]["content"]["text"]).get("data") or {}).get("issuer")
        if issuer is None:
            continue
        depth, fields = complexity(req["query"])
        problems = []
        if depth > MAX_DEPTH or fields > MAX_FIELDS:
            problems.append(f"query complexity {depth} levels / {fields} fields exceeds {MAX_DEPTH} / {MAX_FIELDS}")
        claims = []
        for c in issuer.get("claims", []):
            value, bad = amount(c.get("amount"))
            if bad:
                problems.append(f"{c['id']}: {bad}")
            claims.append({"id": c["id"], "amount": value, "currency": c.get("currency")})
        recs.append({"issuer": issuer["id"], "name": issuer.get("name"),
                     "parents": sorted(p["id"] for p in issuer.get("parents", [])),
                     "claims": sorted(claims, key=lambda c: c["id"]), "queryDepth": depth, "queryFields": fields,
                     "accepted": not problems})
        if problems:
            rejected.append({"issuer": issuer["id"], "problems": sorted(problems)})
    recs.sort(key=lambda r: (r["issuer"], r["queryDepth"]))
    outcome = {"responses": len(recs), "accepted": sum(r["accepted"] for r in recs),
               "rejected": sorted(rejected, key=lambda r: r["issuer"]),
               "limits": {"depth": MAX_DEPTH, "fields": MAX_FIELDS}}
    return Exchange(normalized=recs, effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    live = HERE / "live"
    tsc = live / "node_modules/.bin/tsc"
    if not tsc.exists():
        env.run("npm", "ci", "--no-audit", "--no-fund", cwd=live, timeout=600)
    version = env.run(str(tsc), "--version", cwd=live).split()[-1]
    har = json.loads((HERE / "fixtures/happy.har").read_bytes())
    with tempfile.TemporaryDirectory(dir=live) as d:
        work = Path(d)
        (work / "types.ts").write_text((live / "types.ts").read_text())
        lines = ['import type { IssuerResponse } from "./types.js";', "const responses: IssuerResponse[] = ["]
        lines += [e["response"]["content"]["text"] + "," for e in har["log"]["entries"]]
        lines += ["];", "for (const r of responses) console.log(JSON.stringify(r));", "export {};"]
        (work / "check.ts").write_text("\n".join(lines) + "\n")
        env.run(str(tsc), "--strict", "--target", "es2022", "--module", "nodenext", "--moduleResolution", "nodenext",
                "--outDir", str(work / "out"), str(work / "check.ts"), str(work / "types.ts"), cwd=live, timeout=300)
        printed = env.run("node", str(work / "out/check.js")).splitlines()
    for e, text in zip(har["log"]["entries"], printed, strict=True):
        e["response"]["content"]["text"] = text
    return LiveResult(version=version, exchange=exchange(json.dumps(har).encode(), "happy"),
                      detail={"typeChecked": len(printed), "types": "live/types.ts", "flags": "--strict"})


CONTRACT = Contract(
    id="T42",
    source_format="HAR 1.2 captures of GraphQL-over-HTTP JSON (query, variables → data)",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.har",
                "Two issuer queries within the limits (2 levels, 10 fields): an amount as a GraphQL Int and one as a "
                "BigInt decimal string beyond 2^53, both accepted; a parent with no parents or claims."),
           Case("edge", "fixtures/edge.har",
                "README acceptance: a query nested six levels deep is rejected for complexity; a response with a raw "
                "driver Integer {low, high} and a JSON number beyond 2^53 - 1 is rejected for unsafe graph "
                "integers. Which UI changes break evidence displays needs the real front end.")],
    exchange=exchange,
    live=Live(kind="tool", version="7.1.2", check=live_check,
              note="typescript 7.1.2 (npm, pinned by live/package-lock.json) type-checks the happy responses "
                   "against live/types.ts in strict mode; Node v25.6.0 runs the emitted JavaScript"),
    activation="Generate live/types.ts-style response types from the API's GraphQL schema, type-check client "
               "fixtures in CI, and run the adapter on captured responses; configure the GraphQL server's depth and "
               "cost limits to the same values.",
    upstream="TypeScript 7.1.2; GraphQL over HTTP; HAR 1.2",
    license="Apache-2.0",
)
