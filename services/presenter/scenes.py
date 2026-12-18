"""The console's architecture catalog: every gateway request the analyst console makes, with its persona and as-of,
and the guided walkthrough (README "Guided walkthrough") as steps over those requests.

One catalog serves three consumers, so they cannot drift apart:
- the console (GET /presenter/scenes) builds each screen from its views;
- the end-to-end verification (services/presenter/rehearse.py) walks the steps and checks each step's expectation;
- the recording (services/presenter/record.py) stores every view's response in every state, so the recorded run
  answers exactly the requests the console makes.

As-of values are fixed moments from the fixture (the console's as-of clock steps between them). Free as-of input is a
live-mode convenience; a recording only holds these.
"""

from __future__ import annotations

import json

QUESTION = "Why did Atlas exceed 40% on June 1?"
JUNE1_B, JUNE1, JUNE3 = "2026-06-01T00:00:00Z", "2026-06-01T12:00:00Z", "2026-06-03T00:00:00Z"
FIXED_F, LATER_F = "2026-06-02T12:00:00Z", "2026-06-20T00:00:00Z"
V1, V2 = "cf-control@1", "cf-control@2"


def _view(vid: str, label: str, persona: str, path: str, body: dict | None = None, as_of: str | None = None,
          **extra) -> dict:
    return {"id": vid, "label": label, "persona": persona, "method": "POST" if body is not None else "GET",
            "path": path, "body": body, "asOf": as_of, **extra}


def _ask(vid, label, persona, retrieval, as_of=JUNE1, definition=None):
    body = {"question": QUESTION, "asOf": as_of, "retrieval": retrieval, **({"definition": definition}
                                                                             if definition else {})}
    return _view(vid, label, persona, "/research/ask", body, as_of, retrieval=retrieval, definition=definition)


def catalog(run: str) -> dict:
    scenes = [
        {"id": "A", "title": "Payment P7 at decision time", "team": "Fraud operations",
         "decision": "Hold payment P7 for review before it settles?", "personas": ["fraud_analyst"],
         "views": [_view("a.network", "Network as of the decision", "fraud_analyst", "/cases/P7/network"),
                   _view("a.replay", "Replay the payment stream (idempotent)", "fraud_analyst", "/demo/replay",
                         {"fixture": "stream", "run": run}, mutates=False)]},
        {"id": "B", "title": "Who controls Coral Components", "team": "Commercial credit (KYC)",
         "decision": "Which customers does a new filing affect?", "personas": ["credit_analyst"],
         "views": [_view("b.0601", "June 1", "credit_analyst", f"/parties/CO/control?asOf={JUNE1_B}", as_of=JUNE1_B),
                   _view("b.0603", "June 3", "credit_analyst", f"/parties/CO/control?asOf={JUNE3}", as_of=JUNE3)]},
        {"id": "C", "title": "FUND1 group concentration", "team": "Portfolio risk",
         "decision": "Which limit checks must look through subsidiaries?", "personas": ["portfolio_risk"],
         "views": [_view("c.0601", "June 1", "portfolio_risk", f"/portfolios/FUND1/exposure?asOf={JUNE1}", as_of=JUNE1),
                   _view("c.0603", "June 3", "portfolio_risk", f"/portfolios/FUND1/exposure?asOf={JUNE3}",
                         as_of=JUNE3)]},
        {"id": "D", "title": "Models at a fixed review budget", "team": "Fraud analytics",
         "decision": "How much loss could a fixed review team address?", "personas": ["fraud_analyst"],
         "views": [_view("d.compare", "Recorded model comparison", "fraud_analyst", "/models/compare")]},
        {"id": "E", "title": "Why did Atlas exceed 40%?", "team": "Research and audit",
         "decision": "Which claims must be reproducible for audit?", "personas": ["research", "credit_analyst"],
         "views": [_ask("e.graph", "Graph retrieval", "research", "graph"),
                   _ask("e.text", "Vector-only retrieval", "research", "text"),
                   _ask("e.restricted", "Graph retrieval, credit analyst", "credit_analyst", "graph")]},
        {"id": "F", "title": "The bad PX7 price", "team": "Data platform and pricing",
         "decision": "Who signs off the restatement, and who saw the bad value?", "personas": ["data_platform"],
         "views": [_view("f.fixed", "Correction published", "data_platform",
                         f"/incidents/PX7/impact?asOf={FIXED_F}", as_of=FIXED_F),
                   _view("f.later", "Three weeks later", "data_platform",
                         f"/incidents/PX7/impact?asOf={LATER_F}", as_of=LATER_F)]},
        {"id": "G", "title": "Two definitions of control", "team": "Chief data office and portfolio risk",
         "decision": "Which definition of control does each limit system use?",
         "personas": ["portfolio_risk", "credit_analyst", "research"],
         "views": [_view("g.diff", "Ontology diff v1 to v2", "portfolio_risk",
                         f"/ontology/diff?from={V1}&to={V2}&asOf={JUNE3}", as_of=JUNE3),
                   *[_view(f"g.exposure.{v[-1]}", f"Group exposure under {v}", "portfolio_risk",
                           f"/portfolios/FUND1/exposure?asOf={JUNE3}&definition={v}", as_of=JUNE3, definition=v)
                     for v in (V1, V2)],
                   *[_view(f"g.control.{v[-1]}", f"Control of CO under {v}", "credit_analyst",
                           f"/parties/CO/control?asOf={JUNE3}&definition={v}", as_of=JUNE3, definition=v)
                     for v in (V1, V2)],
                   *[_ask(f"g.ask.{v[-1]}", f"Assistant under {v}", "research", "graph", JUNE3, v) for v in (V1, V2)]]},
    ]
    return {"run": run, "scenes": scenes, "runbook": runbook(), "states": ["original", "corrected", "paused",
                                                                           "filing-removed"]}


def runbook() -> list[dict]:
    """README 'Guided walkthrough'. state: what the systems must show before the step; sees: what the step's view
    shows; ask: the design question the step answers; expect: what the end-to-end verification checks in the step's
    view (a dotted path into the response and the value it must have). `at` stays as a stable step key (verification
    reports and recordings carry it); the console does not show it."""
    return [
        {"at": "0-2", "scene": "A", "state": "original", "view": "a.network",
         "action": "Select Northstar Bank and replay payment P7 twice",
         "sees": "One payment, one alert candidate, an evidence path to a previously confirmed case",
         "ask": "What does the analyst see before opening other tools?",
         "expect": [["graph.flagged", True], ["baseline.flagged", False], ["alerts.#", 1], ["graph.paths.0.case", "K1"]],
         "also": [{"view": "a.replay", "expect": [["accepted", 0], ["alerts.opened", 0], ["alerts.alreadyOpen", 1]]},
                  {"view": "a.replay", "expect": [["accepted", 0], ["alerts.opened", 0], ["alerts.alreadyOpen", 1]]},
                  {"view": "a.network", "expect": [["alerts.#", 1]]}]},
        {"at": "2-5", "scene": "B", "state": "original", "view": "b.0601",
         "action": "Expand the payee's owners, then switch to the corrected ownership sample",
         "sees": "Two verified control links to Atlas Holdings; the correction withdraws one",
         "ask": "How do you find every customer affected by a new filing?",
         "expect": [["verifiedControlPaths.0", ["AT", "BR", "CO"]], ["stale", False]]},
        {"at": "5-8", "scene": "C", "state": "original", "view": "c.0601", "action": "Open the portfolio view",
         "sees": "Direct holdings show 20% Atlas. Adding the controlled issuer raises group concentration to 50%",
         "ask": "Which limit checks look through subsidiaries?",
         "expect": [["direct.issuerId=AT.bps", 2000], ["groups.groupId=AT.bps", 5000],
                    ["groups.groupId=AT.breached", True]]},
        {"at": "8-11", "scene": "D", "state": "original", "view": "d.compare",
         "action": "Compare models on a held-out period",
         "sees": "A feature explanation for P7 and cohort metrics for both models",
         "ask": "How much loss could a fixed review team address?", "expect": [["explanation.paymentId", "P7"]],
         "needs": "make history && make models"},
        {"at": "11-14", "scene": "E", "state": "original", "view": "e.graph",
         "action": "Ask why Atlas matters and inspect citations; switch to the credit analyst",
         "sees": "Two different sources substantiate the ownership chain. A restricted persona sees less",
         "ask": "Which claims must be reproducible for audit?",
         "expect": [["abstained", False], ["citations.#", 2]],
         "also": [{"view": "e.restricted", "expect": [["abstained", True], ["abstentionReason", "not_permitted"]]}]},
        {"at": "14-17", "scene": "F", "state": "original", "view": "f.fixed",
         "action": "Correct the S7 price from $125 to $100",
         "sees": "A $25 million valuation change traced to pipelines, portfolios, client accounts, reports and "
                 "entitled advisers", "ask": "Who signs off the restatement, and who saw the bad value?",
         "expect": [["overstatementMinor", 2500000000]]},
        {"at": "17-20", "scene": "G", "state": "corrected", "view": "g.exposure.1",
         "action": "Switch the control definition from v1 to v2",
         "sees": "Same June 3 facts: 20% verified under v1, 50% under v2. Graph, BI export and assistant agree and "
                 "name the version", "ask": "Which definition of control does each limit system use?",
         "expect": [["groups.groupId=AT.bps", 2000], ["definition.definitionId", "cf-control@1"]],
         "also": [{"view": "g.exposure.2", "expect": [["groups.groupId=AT.bps", 5000]]},
                  {"view": "g.diff", "expect": [["moved", ["B", "C", "E"]]]}]},
        {"at": "20-21", "scene": "E", "state": "filing-removed", "view": "e.graph",
         "action": "Remove a filing", "sees": "Explicit abstention. Reset to a known snapshot",
         "ask": "Who owns the intervention when evidence is missing or stale?",
         "expect": [["abstained", True], ["abstentionReason", "insufficient_evidence"]]},
        {"at": "20-21", "scene": "C", "state": "paused", "view": "c.0603", "action": "Or pause ingestion",
         "sees": "Stale status: the correction waits at the source, the figures do not move",
         "ask": "Who owns the intervention when evidence is missing or stale?",
         "expect": [["stale", True], ["groups.groupId=AT.bps", 5000]]},
    ]


def views(cat: dict) -> dict[str, dict]:
    return {v["id"]: v for s in cat["scenes"] for v in s["views"]}


def request_key(state: str, persona: str, method: str, path: str, body: dict | None) -> str:
    """The recording's lookup key. console/src/api.ts builds the same string."""
    return f"{state}|{persona}|{method} {path}|{json.dumps(body, sort_keys=True, separators=(',', ':')) if body else ''}"


def pick(obj, path: str):
    """Dotted path into a response: `a.0.b` indexes lists, `a.#` is a length, `a.k=v.b` selects the list item whose k
    equals v."""
    cur = obj
    for part in path.split("."):
        if part == "#":
            cur = len(cur)
        elif "=" in part:
            k, v = part.split("=", 1)
            cur = next((x for x in cur if str(x.get(k)) == v), None)
        elif isinstance(cur, list):
            cur = cur[int(part)]
        else:
            cur = cur.get(part) if isinstance(cur, dict) else None
        if cur is None:
            return None
    return cur
