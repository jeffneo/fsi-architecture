"""T55 FINOS FDC3: desktop intents with instrument context → permissioned graph lookups (README T55).

Source: FDC3 2.2 Desktop Agent Communication Protocol (DACP) app request messages (raiseIntentRequest,
broadcastRequest) as the bridge receives them from a desktop agent, grouped by the authenticated desktop session the
agent opened. The messages carry FDC3 context JSON (fdc3.instrument with id.ISIN, fdc3.portfolio, ...). The user is a
property of the session (the desktop's SSO), never of a message: the DACP meta block admits only requestUuid,
timestamp and source, and its schema says a desktop agent should determine the source itself to avoid spoofing.

Normalized: one record per message: who (session user), when (meta.timestamp), which intent and context, the ISIN, the
decision and, for an authorized action, the graph lookup the bridge makes (a core canonical tool and its parameters,
with the portfolios the user may see at that moment). Effect: none in the graph (lookups are reads); the outcome is
what the operator sees: authorized, denied and rejected actions with reasons, context-only broadcasts, ignored
entitlement claims inside contexts.

README acceptance: "Reauthorize per desktop action. A context message is not an entitlement." Every action is checked
against the entitlement store as of its own timestamp (no decision is cached across actions); a broadcast context
triggers no lookup; fields inside a context (portfolio ids, custom "x-entitlements") never widen what the user sees.

The entitlement store and security master below are synthetic stand-ins for the permissioned issuer and holdings API
(in this repo, OpenFGA T80 and the graph's security master).

Live: the happy capture goes through the official FDC3 package (@finos/fdc3 2.2.3, npm, in live/): every DACP message
is validated and re-serialized by the package's own BrowserTypes.Convert and every context by its context Convert
(both throw on schema violations); the adapter runs on the package's output.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
TENANT = "N"
INTENTS = {"ViewHoldings": "holdings", "ViewAnalysis": "issuer-risk"}  # intent → capability it needs

# Synthetic security master (ISIN → graph security and issuer). "ZZ" is a user-assigned code: never a real ISIN.
SECURITIES = {
    "ZZT55HALV264": {"securityId": "T55-S-HALV26", "issuerId": "T55-P-HALV"},
    "ZZT55NORD284": {"securityId": "T55-S-NORD28", "issuerId": "T55-P-NORD"},
    "ZZT55LUMN301": {"securityId": "T55-S-LUMN30", "issuerId": "T55-P-LUMN"},
}
# Synthetic entitlement store: capability grants with validity, evaluated per action at the action's timestamp.
GRANTS = [
    {"user": "T55-U-TRADER1", "capability": "holdings", "portfolio": "T55-PF-CREDIT",
     "from": "2026-06-01T00:00:00Z", "to": None},
    {"user": "T55-U-TRADER1", "capability": "holdings", "portfolio": "T55-PF-EMD",
     "from": "2026-06-01T00:00:00Z", "to": "2026-06-03T09:05:00Z"},
    {"user": "T55-U-ANALYST2", "capability": "holdings", "portfolio": "T55-PF-EMD",
     "from": "2026-06-01T00:00:00Z", "to": None},
    {"user": "T55-U-ANALYST2", "capability": "issuer-risk", "portfolio": None,
     "from": "2026-06-01T00:00:00Z", "to": None},
]
ENTITLEMENT_FIELDS = {"x-entitlements", "entitlements", "portfolios", "permissions"}


def _at(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def grants(user: str | None, capability: str, at: str) -> list[dict]:
    if not user:
        return []
    t = _at(at)
    return [g for g in GRANTS if g["user"] == user and g["capability"] == capability
            and _at(g["from"]) <= t and (g["to"] is None or _at(g["to"]) > t)]


def _claims(ctx: dict) -> int:
    """Entitlement-like fields inside a context (top level or id): counted, never used."""
    n = sum(1 for k in ctx if k in ENTITLEMENT_FIELDS)
    n += sum(1 for k in (ctx.get("id") or {}) if k in {"portfolioId", *ENTITLEMENT_FIELDS})
    return n


def decide(session: dict, msg: dict) -> tuple[dict, int]:
    meta, payload = msg["meta"], msg["payload"]
    ctx = payload.get("context") or {}
    at = meta["timestamp"].replace(".000Z", "Z")
    isin = (ctx.get("id") or {}).get("ISIN")
    rec = {"requestUuid": meta["requestUuid"], "at": at, "sessionId": session["sessionId"], "user": session["user"],
           "app": (meta.get("source") or {}).get("appId"), "messageType": msg["type"],
           "intent": payload.get("intent"), "contextType": ctx.get("type"), "isin": isin,
           "decision": None, "reason": None, "lookup": None}
    claims = _claims(ctx)
    if msg["type"] == "broadcastRequest":
        return {**rec, "decision": "context-only", "reason": "a broadcast context is not an action"}, claims
    if msg["type"] != "raiseIntentRequest":
        return {**rec, "decision": "rejected", "reason": f"unsupported message {msg['type']}"}, claims
    cap = INTENTS.get(payload["intent"])
    if cap is None:
        return {**rec, "decision": "rejected", "reason": f"unsupported intent {payload['intent']}"}, claims
    if ctx.get("type") != "fdc3.instrument" or not isin:
        return {**rec, "decision": "rejected", "reason": "no fdc3.instrument with id.ISIN"}, claims
    sec = SECURITIES.get(isin)
    if sec is None:
        return {**rec, "decision": "rejected", "reason": "unknown ISIN"}, claims
    if not session["user"]:
        return {**rec, "decision": "denied", "reason": "no authenticated user on the desktop session"}, claims
    held = grants(session["user"], cap, at)
    if not held:
        return {**rec, "decision": "denied", "reason": f"no {cap} grant in force at the action time"}, claims
    if cap == "holdings":
        lookup = {"tool": "security_positions", "tenant": TENANT, "securityId": sec["securityId"], "partyId": None,
                  "asOf": at, "portfolios": sorted(g["portfolio"] for g in held)}
    else:
        lookup = {"tool": "party_by_id", "tenant": TENANT, "securityId": None, "partyId": sec["issuerId"],
                  "asOf": at, "portfolios": []}
    return {**rec, "decision": "authorized", "lookup": lookup}, claims


def exchange(raw: bytes, case: str) -> Exchange:
    cap = json.loads(raw)
    recs, claims = [], 0
    for s in cap["sessions"]:
        for m in s["messages"]:
            r, c = decide(s, m)
            recs.append(r)
            claims += c
    recs.sort(key=lambda r: (r["at"], r["requestUuid"]))
    actions = [r for r in recs if r["messageType"] == "raiseIntentRequest"]
    outcome = {
        "messages": len(recs),
        "actions": len(actions),
        "authorizationChecks": sum(1 for r in actions if r["decision"] in ("authorized", "denied")),
        "authorized": sum(1 for r in recs if r["decision"] == "authorized"),
        "denied": [{"requestUuid": r["requestUuid"], "reason": r["reason"]} for r in recs if r["decision"] == "denied"],
        "rejected": [{"requestUuid": r["requestUuid"], "reason": r["reason"]} for r in recs
                     if r["decision"] == "rejected"],
        "contextOnly": sum(1 for r in recs if r["decision"] == "context-only"),
        "ignoredContextClaims": claims,
    }
    return Exchange(normalized=recs, effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    live = HERE / "live"
    if not (live / "node_modules/@finos/fdc3/package.json").is_file():
        env.run("npm", "ci", "--no-audit", "--no-fund", cwd=live, timeout=300)
    out = json.loads(env.run("node", str(live / "roundtrip.mjs"), str(HERE / "fixtures/happy.dacp.json"), cwd=live))
    raw = json.dumps(out["capture"]).encode()
    return LiveResult(version=out["version"], exchange=exchange(raw, "happy"), detail=out["detail"])


CONTRACT = Contract(
    id="T55",
    source_format="FDC3 2.2 DACP app request messages (raiseIntentRequest, broadcastRequest) with FDC3 context JSON "
                  "(fdc3.instrument id.ISIN, fdc3.portfolio), grouped by authenticated desktop session",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.dacp.json",
                "A trader's ViewHoldings on an instrument becomes a security_positions lookup limited to the two "
                "portfolios the trader holds grants for; an analyst's ViewAnalysis becomes an issuer lookup; a "
                "broadcast instrument context triggers nothing."),
           Case("edge", "fixtures/edge.dacp.json",
                "README acceptance: reauthorize per desktop action; a context message is not an entitlement. The same "
                "trader repeats ViewHoldings after one grant is revoked mid-session and sees one portfolio, not two "
                "(no cached decision); a broadcast fdc3.portfolio and an 'x-entitlements' field inside a context grant "
                "nothing; an unauthenticated session, a missing capability, a ticker-only context, an unknown ISIN "
                "and an unsupported intent are refused. The entitlement store is a synthetic stand-in; checking a "
                "live OpenFGA store per action is left to activation.")],
    exchange=exchange,
    live=Live(kind="tool", version="2.2.3", check=live_check, compare="exact",
              note="official @finos/fdc3 2.2.3 (npm, pinned in live/package.json): BrowserTypes.Convert validates and "
                   "re-serializes each DACP message, the context Convert each context; the adapter reads the result. "
                   "No desktop agent runs: FDC3 is a standard whose desktop agents are vendor products; the package's "
                   "own schema types are the product exercised here."),
    activation="Run the bridge behind the desktop agent (or an FDC3 app it hosts) so it receives raiseIntentRequest "
               "messages with the agent-determined source; take the user from the desktop SSO session, never from a "
               "message; replace GRANTS with an entitlement check per action (OpenFGA T80 check at meta.timestamp) "
               "and SECURITIES with the security master; then call the named core tool.",
    upstream="FDC3 2.2 (DACP, context schemas); @finos/fdc3 2.2.3",
    license="Apache-2.0",
)
