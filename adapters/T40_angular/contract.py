"""T40 Angular: the data contract of a claims-portal graph component that wraps the Neo4j Visualization Library
(README T40).

Source: the component's input binding as the server sends it (TypeScript interface ClaimPathsInput, serialized as
JSON): claimId, the viewer's scopes, the hop bound and paths[] in NVL's data shape (nodes {id, caption, scope?},
relationships {id, from, to, caption}); plus the component's last outputs (expand, selected).
Normalized: one record per path the component may render: claimId, pathIndex, node ids, relationship types, hops.
Effect: none (operational: a UI contract).
Acceptance (README: "Dispose listeners on navigation and scope expansions server-side"): the contract is that every
path the server returns, including the answer to an expand output, is already inside the viewer's scopes and the hop
bound, and every relationship joins nodes of its own path. The adapter checks the payload and reports each path that
breaks this (an out-of-scope node, a dangling relationship, too many hops) instead of letting the client filter it.
Listener disposal on navigation is behaviour of the running component and is not shown by a payload: it needs the
live check, which is blocked (see live_blocker).
"""

from __future__ import annotations

import json

from adapters.contract import Case, Contract, Exchange


def exchange(raw: bytes, case: str) -> Exchange:
    doc = json.loads(raw)
    scopes, max_hops = set(doc.get("viewerScopes", [])), doc.get("maxHops", 3)
    recs, problems = [], []
    for i, p in enumerate(doc.get("paths", [])):
        ids = [n["id"] for n in p["nodes"]]
        bad = []
        hidden = [n["id"] for n in p["nodes"] if n.get("scope") and n["scope"] not in scopes]
        if hidden:
            bad.append(f"out-of-scope nodes {hidden}: the expansion was not scoped server-side")
        dangling = [r["id"] for r in p["relationships"] if r["from"] not in ids or r["to"] not in ids]
        if dangling:
            bad.append(f"relationships {dangling} join nodes outside the path")
        if len(p["relationships"]) > max_hops:
            bad.append(f"{len(p['relationships'])} hops exceed the bound {max_hops}")
        if bad:
            problems.append({"pathIndex": i, "problems": bad})
            continue
        recs.append({"claimId": doc["claimId"], "pathIndex": i, "nodeIds": ids,
                     "relTypes": [r["caption"] for r in p["relationships"]], "hops": len(p["relationships"])})
    outcome = {"claimId": doc["claimId"], "paths": len(doc.get("paths", [])), "renderable": len(recs),
               "rejected": problems, "outputs": doc.get("outputs", {})}
    return Exchange(normalized=recs, effect=None, outcome=outcome)


CONTRACT = Contract(
    id="T40",
    source_format="JSON of the Angular component's input binding (ClaimPathsInput: claimId, paths[] in NVL node and "
                  "relationship shape) and its outputs",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.input.json",
                "A claim with two two-hop paths (policy holder, claimant's device) inside the viewer's scope: both "
                "render; the selected output names a party."),
           Case("edge", "fixtures/edge.input.json",
                "README acceptance (the payload part): the answer to expand(T40-PA2) from an endpoint that does not "
                "scope expansions holds an SIU node outside the viewer's scopes, a relationship to a node not in its "
                "path and a four-hop path; all three are rejected, one path renders. Disposing NVL listeners on "
                "navigation is component behaviour and is not tested here.")],
    exchange=exchange,
    live=None,
    live_blocker="Not run. A live check would have to mount the component in a browser, feed it this input, navigate "
                 "away and observe that the NVL instance and its listeners are destroyed. NVL renders to canvas/WebGL "
                 "and Angular needs a DOM, so that takes a headless browser plus an Angular test harness. Neither is "
                 "pinned in this repository: no Playwright or Karma, no Chromium. Compiling a standalone component "
                 "with @angular/compiler-cli would check the input type but read nothing back from the product, so "
                 "it would not earn 'live verified'.",
    activation="Have the portal's API return ClaimPathsInput already scoped and bounded (expansions included); run "
               "the adapter on recorded API answers in CI; in the component, call nvl.destroy() in ngOnDestroy and "
               "unsubscribe router events.",
    upstream="Angular 21 component input/output conventions; Neo4j Visualization Library (NVL) node/relationship "
             "shape",
    license="MIT (Angular); NVL is distributed under Neo4j's licence terms",
)
