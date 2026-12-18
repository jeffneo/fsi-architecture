"""Architecture A decision logic, shared by the local replay, the Kafka alert worker and the golden tests.

assess() compares the incumbent direct prior-case lookup with the two-hop device expansion, as of the moment the
payment was observed. raise_alert() opens at most one review per (payment, rule), so replays never duplicate reviews.
Both use ontology tools only.
"""

from __future__ import annotations

from graph.tools import run_tool

RULE = "device-2hop"
MAX_DEVICE_DEGREE = 25
LIMIT = 100


def assess(session, tenant: str, payment_id: str, as_of: str | None = None) -> dict | None:
    """None when the payment is unknown as of as_of. Default as_of: the latest version's observedAt (decision time)."""
    probe = as_of or "9999-12-31T23:59:59Z"
    pay = run_tool(session, "payment_as_of", tenant=tenant, paymentId=payment_id, asOf=probe)
    if not pay:
        return None
    p = pay[0]
    # decision time: when the first version arrived, unless the caller asks about another moment
    at = as_of or min(h["observedAt"] for h in p["history"])
    direct = run_tool(session, "account_prior_cases", tenant=tenant, accountId=p["payerId"], asOf=at, limit=LIMIT)
    rows = run_tool(session, "account_device_network", tenant=tenant, accountId=p["payerId"], asOf=at,
                    maxDeviceDegree=MAX_DEVICE_DEGREE, limit=LIMIT)
    paths, hubs, future = [], [], []
    for r in rows:
        if r["hub"]:
            hubs.append({"deviceId": r["deviceId"], "shared": r["shared"], "degree": r["degree"]})
        elif r["caseId"] is not None and r["known"]:
            paths.append({"account": p["payerId"], "device": r["deviceId"], "linkedAccount": r["linkedAccountId"],
                          "case": r["caseId"], "deviceSeenAt": r["seenAt"], "linkedSeenAt": r["linkedSeenAt"],
                          "caseKnownAt": r["caseKnownAt"]})
        elif r["caseId"] is not None:
            future.append({"caseId": r["caseId"], "via": r["deviceId"], "knownAt": r["caseKnownAt"]})
    future += [{"caseId": c["caseId"], "via": "direct", "knownAt": c["knownAt"]} for c in direct if not c["known"]]
    return {
        "paymentId": p["paymentId"], "payerId": p["payerId"], "payeeId": p["payeeId"], "run": p["run"],
        "decisionAsOf": at, "version": p["version"], "active": p["active"], "status": p["type"],
        "history": p["history"],
        "baseline": {"method": "direct prior-case lookup",
                     "directPriorCases": [c["caseId"] for c in direct if c["known"]]},
        "paths": sorted(paths, key=lambda x: (x["device"], x["linkedAccount"], x["case"])),
        "exclusions": {"hubDevices": sorted(hubs, key=lambda x: x["deviceId"]),
                       "futureCases": sorted(future, key=lambda x: (x["caseId"], x["via"]))},
        "evidenceIds": sorted({f"case:{x['case']}" for x in paths} | {f"device:{x['device']}" for x in paths}
                              | {f"payment:{p['paymentId']}:v{h['version']}" for h in p["history"]}),
        "limits": {"maxDeviceDegree": MAX_DEVICE_DEGREE, "rows": LIMIT, "hops": 2},
    }


def raise_alert(session, tenant: str, assessment: dict, source: str = "ledger") -> dict | None:
    """Open one candidate when the graph finds a path the baseline missed or confirmed. Idempotent."""
    if not assessment or not assessment["paths"] or not assessment["active"]:
        return None
    cases = sorted({x["case"] for x in assessment["paths"]})
    first = min(assessment["history"], key=lambda h: h["version"])
    res = run_tool(session, "alert_candidate_upsert", tenant=tenant, run=assessment["run"], paymentSource=source,
                   paymentId=assessment["paymentId"], paymentVersion=first["version"], rule=RULE, caseIds=cases,
                   observedAt=assessment["decisionAsOf"])
    return res[0] if res else None
