"""T64 FINOS CALM: declared architecture → normalized service identities and declared call dependencies, compared with
observed traffic (README T64).

Source: a CALM 1.0 architecture document (nodes, relationships with unique-id, node controls, document metadata).
Observed calls (from trace aggregates such as T30's) may be attached as document metadata "observed-calls".
Normalized: one record per declared 'connects' relationship between service-like nodes: the relationship id, source and
destination as normalized identities (lower case, runs of other characters → '-'), the identifiers as declared, and
the protocol.
Effect (operations bundle): an Application per normalized identity and a CALLS edge with evidence "declared" per
distinct (source, destination), in force from the document's metadata "effective-from".
Acceptance (README: "Normalize service identities. Separate undocumented traffic from confirmed violations."):
'Payments_API' and 'payments_api' are one identity (an alias group is reported, the duplicate declaration is one edge);
each observed call is classified as declared, undocumented (not declared, no control forbids it) or a violation (it
breaks a declared control, here the destination's segregation control's allowed-callers).

Live: the pinned FINOS CALM CLI (@finos/calm-cli 1.76.0, installed by npm ci in live/) validates the happy fixture
against the CALM 1.0 schema (the control requirement resolves to live/controls through a URL mapping, no network);
it must report no errors or warnings and the adapter must produce expected/happy.json from the validated document.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t64"
TENANT = "N"
SERVICE_TYPES = {"service", "system", "database", "webclient"}
DEFAULT_FROM = "2026-01-01T00:00:00Z"


def canon(uid: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", uid.lower()).strip("-")


def _meta(doc: dict) -> dict:
    md = doc.get("metadata") or {}
    out = {}
    for item in md if isinstance(md, list) else [md]:
        out.update(item)
    return out


def exchange(raw: bytes, case: str) -> Exchange:
    doc = json.loads(raw)
    meta = _meta(doc)
    at = meta.get("effective-from", DEFAULT_FROM)
    nodes = {n["unique-id"]: n for n in doc.get("nodes", [])}
    services = {uid for uid, n in nodes.items() if n.get("node-type") in SERVICE_TYPES}
    aliases: dict[str, list[str]] = {}
    for uid in services:
        aliases.setdefault(canon(uid), []).append(uid)
    recs = []
    for r in doc.get("relationships", []):
        conn = r.get("relationship-type", {}).get("connects")
        if not conn:
            continue
        s, d = conn["source"]["node"], conn["destination"]["node"]
        if s not in services or d not in services:
            continue
        recs.append({"relationship": r["unique-id"], "source": canon(s), "destination": canon(d),
                     "declaredSource": s, "declaredDestination": d, "protocol": r.get("protocol")})
    recs.sort(key=lambda x: (x["source"], x["destination"], x["relationship"]))
    declared = sorted({(x["source"], x["destination"]) for x in recs})
    allowed: dict[str, set[str]] = {}
    for uid in services:
        for ctl in (nodes[uid].get("controls") or {}).values():
            for req in ctl.get("requirements", []):
                callers = (req.get("config") or {}).get("allowed-callers")
                if callers is not None:
                    allowed.setdefault(canon(uid), set()).update(canon(c) for c in callers)
    observed: dict[str, list] = {"declared": [], "undocumented": [], "violations": []}
    for o in meta.get("observed-calls", []):
        s, d = canon(o["source"]), canon(o["destination"])
        item = {"source": s, "destination": d, "spans": o.get("spans")}
        if d in allowed and s not in allowed[d]:
            observed["violations"].append({**item, "control": "allowed-callers"})
        elif (s, d) in declared:
            observed["declared"].append(item)
        else:
            observed["undocumented"].append(item)
    for v in observed.values():
        v.sort(key=lambda x: (x["source"], x["destination"]))
    eff = Effect()
    for ident in sorted(aliases):
        name = nodes[min(aliases[ident])]["name"]
        eff.nodes.append(node("Application", {"tenant": TENANT, "id": f"T64:{ident}"}, name=name, source="calm",
                              sourceId=ident, version=1, observedAt=at, effectiveFrom=at, run=RUN))
    for s, d in declared:
        eff.rels.append(rel("CALLS", ("Application", {"tenant": TENANT, "id": f"T64:{s}"}),
                            ("Application", {"tenant": TENANT, "id": f"T64:{d}"}),
                            {"tenant": TENANT, "source": "calm", "sourceId": f"{doc['unique-id']}:{s}->{d}",
                             "version": 1}, evidence="declared", observedAt=at, effectiveFrom=at, run=RUN))
    outcome = {"architecture": doc["unique-id"], "services": len(aliases),
               "aliasGroups": {k: sorted(v) for k, v in sorted(aliases.items()) if len(v) > 1},
               "declaredEdges": [f"{s}->{d}" for s, d in declared], "observed": observed}
    return Exchange(normalized=recs, effect=eff, outcome=outcome)


def live_check(env) -> LiveResult:
    live = HERE / "live"
    calm = live / "node_modules/.bin/calm"
    if not calm.exists():
        env.run("npm", "ci", "--no-audit", "--no-fund", "--ignore-scripts", cwd=live, timeout=600)
    version = env.run(str(calm), "--version", cwd=live).strip()
    fixture = HERE / "fixtures/happy.calm.json"
    out = env.run(str(calm), "validate", "-a", str(fixture), "-u", "url-mapping.json", "-f", "json",
                  cwd=live, timeout=300)
    report = json.loads(out[out.index("{"):])
    if report["hasErrors"] or report["hasWarnings"]:
        raise RuntimeError(f"CALM validation failed: {json.dumps(report)[:1200]}")
    return LiveResult(version=version, exchange=exchange(fixture.read_bytes(), "happy"),
                      detail={"validation": {k: report[k] for k in ("hasErrors", "hasWarnings")},
                              "schema": "https://calm.finos.org/release/1.0/meta/calm.json"})


CONTRACT = Contract(
    id="T64",
    source_format="FINOS CALM 1.0 architecture JSON (nodes, relationships, controls, metadata)",
    ontology="operations",
    cases=[Case("happy", "fixtures/happy.calm.json",
                "The declared payments architecture: five services and one actor, four declared connects "
                "relationships; the recovery path declares auth-svc-dr, not auth-svc (the dependency S28's traces "
                "contradict). The actor's interacts relationship is not a call dependency."),
           Case("edge", "fixtures/edge.calm.json",
                "README acceptance: 'Payments_API' and 'payments_api' normalize to one identity and their duplicate "
                "declarations to one edge; of three observed calls, one is declared, payments-dr → auth-svc is "
                "undocumented traffic, and reports-svc → ledger-svc breaks the ledger's allowed-callers control (a "
                "confirmed violation).")],
    exchange=exchange,
    live=Live(kind="tool", version="1.76.0", check=live_check,
              note="@finos/calm-cli 1.76.0 (npm, pinned by live/package-lock.json) validates the happy fixture"),
    activation="Keep CALM architecture documents in the architecture repository; run `calm validate` and the "
               "adapter on each change, and attach trace-derived observed calls (T30) as document metadata or join "
               "them in the graph.",
    upstream="FINOS CALM 1.0 schema; @finos/calm-cli 1.76.0",
    license="Apache-2.0",
)
