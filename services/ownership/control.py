"""Architecture B answer shaping over the ontology tool ownership_paths (the gateway mirrors this in Java).

- indirectInterest: every non-circular path of two or more hops, with its cumulative economic stake. Economic interest
  stays in the answer when control is disputed: missing evidence is never zero risk.
- verifiedControlPaths: the longest chains, from the top, in which every hop asserts verified control (evidence).
- controlPaths: the longest chains, from the top, in which every hop is control under the business definition in use
  (architecture G). Under cf-control@1 they equal verifiedControlPaths; a different definition changes them, not the evidence.
- disputedLinks: hops whose current version withdrew verified control (it supersedes a document).
- unverifiedLinks: hops that never had verified control.
- flags: circular and truncated paths, reported, never silently dropped.
"""

from __future__ import annotations

from graph.tools import run_tool
from services import definitions

MAX_PATHS = 200


def _contained(p: tuple, q: tuple) -> bool:
    return len(p) < len(q) and any(q[i:i + len(p)] == p for i in range(len(q) - len(p) + 1))


def _maximal(prefixes: set[tuple]) -> list[list[str]]:
    return [list(p) for p in sorted(prefixes) if not any(_contained(p, q) for q in prefixes)]


def shape(rows: list[dict], definition: dict | None = None) -> dict:
    live = [r for r in rows if not r["circular"]]
    prefixes = {tuple(r["verifiedPrefix"]) for r in live if r["verifiedPrefix"]}
    controlled = {tuple(r["controlPrefix"]) for r in live if r["controlPrefix"]}
    disputed, unverified, evidence = set(), set(), set()
    for r in rows:
        for i, h in enumerate(r["hops"]):
            link = (r["chain"][i], r["chain"][i + 1])
            evidence.add(f"assertion:{h['assertionId']}:v{h['version']}")
            for d in (h["docId"], h["supersedesDocId"]):
                if d:
                    evidence.add(f"doc:{d}")
            if not h["verifiedControl"]:
                (disputed if h["supersedesDocId"] else unverified).add(link)
    return {
        "paths": rows,
        "indirectInterest": [{"path": r["chain"], "stakeBps": r["cumulativeStakeBps"]}
                             for r in live if len(r["hops"]) >= 2],
        "verifiedControlPaths": _maximal(prefixes),
        "controlPaths": _maximal(controlled),
        "definition": definitions.stated(definition) if definition else None,
        "disputedLinks": [list(x) for x in sorted(disputed)],
        "unverifiedLinks": [list(x) for x in sorted(unverified)],
        "flags": {"circular": [r["chain"] for r in rows if r["circular"]],
                  "truncated": [r["chain"] for r in rows if r["truncated"]]},
        "evidenceIds": sorted(evidence),
        "limits": {"hops": 6, "paths": MAX_PATHS},
    }


def control(session, tenant: str, party_id: str, as_of: str, definition: str | None = None) -> dict:
    d = definitions.resolve(session, tenant, as_of, definition)
    return shape(run_tool(session, "ownership_paths", tenant=tenant, partyId=party_id, asOf=as_of,
                          definitionId=d["definitionId"], limit=MAX_PATHS), d)
