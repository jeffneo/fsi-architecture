"""T44 Open Policy Agent: case-scope decisions (subject, case, purpose → allowedIds), checked for missing context and
indirect disclosure (README T44).

Source: OPA decision logs (JSON lines: decision_id, path, input, result, timestamp, labels) for the policy
data.cf.authz.decision (live/policy/authz.rego with its data document live/policy/data.json).
Normalized: one record per decision: subject, groups, scopes, case, purpose, allow, allowedIds, count, reasons.
Decision ids and timestamps are not kept (they identify a log line, not a decision).
Effect: none (operational): the API applies allowedIds inside every Cypher template.
Acceptance (README: "Deny missing context and test indirect disclosure via counts and intermediary nodes"):
- a decision that allows anything while subject, case or purpose is missing (or the purpose is unknown) is a violation;
- a decision whose count differs from the number of allowedIds discloses withheld members through the count;
- intermediaries: the policy withholds a member reached only through a restricted member (T44-P3 through the mna
  mandate T44-M1). The decision log cannot show this on its own; the live check shows the real OPA withholding it.
parse_policy_data() reads the deny rules of a data document (used by the operations bundle, S30).

Live: a real OPA server (1.23.3) loads the policy and data; the check sends each happy input to
POST /v1/data/cf/authz/decision and rebuilds the log from OPA's answers; the adapter must produce expected/happy.json.
"""

from __future__ import annotations

import json
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
PATH = "cf/authz/decision"


def parse_log(raw: bytes) -> list[dict]:
    return [json.loads(line) for line in raw.decode().splitlines() if line.strip()]


def parse_policy_data(raw: bytes) -> list[dict]:
    """The deny rules of an OPA data document ({"cfdata": {"deny": [...]}}): rule, group, and the scope or resource
    the rule removes."""
    rules = json.loads(raw).get("cfdata", {}).get("deny", [])
    return sorted(({"rule": r["rule"], "group": r["group"], "scope": r.get("scope"), "resource": r.get("resource")}
                   for r in rules), key=lambda r: r["rule"])


def normalize(entry: dict) -> dict:
    inp, res = entry.get("input") or {}, entry.get("result") or {}
    subj = inp.get("subject") or {}
    return {"subject": subj.get("id"), "groups": sorted(subj.get("groups", [])), "scopes": sorted(subj.get("scopes", [])),
            "case": inp.get("case"), "purpose": inp.get("purpose"), "allow": bool(res.get("allow")),
            "allowedIds": sorted(res.get("allowedIds", [])), "count": res.get("count"),
            "reasons": sorted(res.get("reasons", []))}


def exchange(raw: bytes, case: str) -> Exchange:
    recs = sorted((normalize(e) for e in parse_log(raw) if e.get("path") == PATH),
                  key=lambda r: (r["subject"] or "", r["case"] or "", r["purpose"] or ""))
    violations = []
    for r in recs:
        missing = [k for k in ("subject", "case", "purpose") if not r[k]]
        if missing and (r["allow"] or r["allowedIds"]):
            violations.append({"subject": r["subject"], "case": r["case"],
                               "problem": f"allowed without context: {', '.join(missing)}"})
        if r["count"] is not None and r["count"] != len(r["allowedIds"]):
            violations.append({"subject": r["subject"], "case": r["case"],
                               "problem": f"count discloses {r['count'] - len(r['allowedIds'])} withheld members"})
    outcome = {"decisions": len(recs), "allowed": sum(r["allow"] for r in recs),
               "denied": sum(not r["allow"] for r in recs),
               "deniedMissingContext": sum(1 for r in recs if not r["allow"]
                                           and any(x.startswith("missing context") for x in r["reasons"])),
               "denyRulesApplied": sorted({x for r in recs for x in r["reasons"] if x.startswith("denied:")}),
               "violations": violations}
    return Exchange(normalized=recs, effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    port = env.port("opa", 8181)
    base = f"http://127.0.0.1:{port}"
    env.wait_for(lambda: env.http("GET", f"{base}/health?bundles")[0] == 200, 60)
    lines = []
    for entry in parse_log((HERE / "fixtures/happy.decisions.jsonl").read_bytes()):
        status, body = env.http("POST", f"{base}/v1/data/{PATH}", {"input": entry["input"]})
        if status != 200:
            raise RuntimeError(f"OPA answered HTTP {status}: {body[:300]!r}")
        lines.append(json.dumps({**entry, "result": json.loads(body).get("result")}))
    version = env.exec("opa", "/opa", "version").splitlines()[0].split(":", 1)[1].strip()
    raw = ("\n".join(lines) + "\n").encode()
    return LiveResult(version=version, exchange=exchange(raw, "happy"),
                      detail={"decisions": len(lines), "policy": "live/policy/authz.rego",
                              "data": "live/policy/data.json"})


CONTRACT = Contract(
    id="T44",
    source_format="OPA decision log JSON lines (OPA 1.x) for data.cf.authz.decision; OPA data document JSON",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.decisions.jsonl",
                "Four decisions of the case-scope policy: an investigator sees two members (the restricted mandate "
                "and the member reached only through it are withheld); an mna-scoped investigator sees all four; a "
                "contractor holding the mna scope is still denied it by a deny rule; a request without a purpose is "
                "denied for missing context."),
           Case("edge", "fixtures/edge.decisions.jsonl",
                "README acceptance: a legacy policy's decisions are checked: one allowed without a purpose (missing "
                "context must deny) and one whose count (4) discloses two withheld members are violations; a "
                "request without a subject correctly denied is not. Withholding intermediaries is shown by the "
                "live policy, not by a log alone.")],
    exchange=exchange,
    live=Live(kind="service", version="1.23.3", check=live_check, compose="live/compose.yml",
              note="openpolicyagent/opa:1.23.3 serving live/policy (authz.rego, data.json); inputs posted to "
                   "/v1/data/cf/authz/decision"),
    activation="Run OPA beside the investigation API with the policy bundle; the API posts {subject, case, purpose} "
               "to /v1/data/cf/authz/decision and passes allowedIds to every Cypher template. Ship OPA decision logs "
               "to the adapter to check every decision.",
    upstream="Open Policy Agent 1.23.3 (Rego v1)",
    license="Apache-2.0",
)
