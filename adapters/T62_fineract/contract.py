"""T62 Apache Fineract: client, loan, guarantor and group API extracts → a related-borrower view (README T62).

Source: an extract of Fineract's REST API responses, verbatim, per Fineract tenant: GET /v1/clients, GET /v1/loans,
GET /v1/loans/{loanId}/guarantors and GET /v1/groups/{groupId}?associations=clientMembers, wrapped as
{"extractedAt": ..., "tenants": [{"tenantIdentifier": ..., "clients": ..., "loans": ..., "guarantors": {loanId: [...]},
"groups": [...]}]}. Fineract keeps each tenant in its own database, so internal ids repeat across tenants.

Normalized: one record per client, loan, guarantor and group (README "client, loan, guarantor, group"). Ids are the
records' Fineract externalIds; a record without one gets T62-<fineract tenant>-<kind>-<internal id>. Money is in minor
units (the loan currency's decimalPlaces): limitMinor is the approved principal, drawnMinor the principal outstanding.
Effect (lending bundle): Party per client, LoanFacility per loan with BORROWS_UNDER, a CreditGuarantee per guarantor
(PROVIDES_CREDIT_GUARANTEE, CREDIT_GUARANTEE_FOR) and a LendingGroup per group with MEMBER_OF_LENDING_GROUP.

README acceptance: "Isolate tenants and avoid treating group membership as default evidence." Every Fineract tenant
maps to its own Connected Finance tenant (TENANTS); an unmapped tenant is rejected whole. Internal ids are resolved
only inside their own tenant: a guarantor whose entityId is not a client of the same tenant is rejected, never matched
to another tenant's client with the same id. Group membership becomes MEMBER_OF_LENDING_GROUP only: no guarantee,
control or shared-default link is inferred from it, and the outcome counts the memberships left as non-evidence.

Live: a real Fineract 1.15.0 (PostgreSQL 18.7) in compose project cf-live-t62. The check creates the happy fixture's
clients, loan product, loans (approve, disburse), guarantor and group through the REST API with Fineract's default
demo user, reads them back with the same four GETs and runs the adapter on the product's own responses.
"""

from __future__ import annotations

import base64
import json
from decimal import Decimal
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t62"
SOURCE = "fineract"
TENANTS = {"default": "N", "coop2": "K"}  # Fineract tenant identifier → Connected Finance tenant
GUARANTOR_TYPES = {1: "CUSTOMER", 2: "STAFF", 3: "EXTERNAL"}


def _date(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, list):
        return f"{v[0]:04d}-{v[1]:02d}-{v[2]:02d}"
    return str(v)[:10]


def _minor(amount, decimals: int) -> int:
    if amount is None:
        return 0
    return int((Decimal(str(amount)) * (10 ** decimals)).to_integral_value())


def _ts(day: str) -> str:
    return f"{day}T00:00:00Z"


def _ref(ft: str, kind: str, rec: dict) -> str:
    return rec.get("externalId") or f"T62-{ft}-{kind}-{rec['id']}"


def parse(raw: bytes) -> tuple[list[dict], dict]:
    doc = json.loads(raw)
    out, rejected, memberships = [], [], 0
    for t in doc["tenants"]:
        ft = t["tenantIdentifier"]
        tenant = TENANTS.get(ft)
        if tenant is None:
            rejected.append({"fineractTenant": ft, "kind": "tenant", "ref": ft,
                             "reason": "Fineract tenant is not mapped to a Connected Finance tenant"})
            continue
        base = {"fineractTenant": ft, "tenant": tenant}
        clients = {c["id"]: c for c in t["clients"]["pageItems"]}
        offices = {c["id"]: c.get("officeName") for c in clients.values()}
        for c in clients.values():
            out.append({**base, "kind": "client", "id": _ref(ft, "client", c), "internalId": c["id"],
                        "name": c.get("displayName") or c.get("fullname"),
                        "partyType": "Company" if (c.get("legalForm") or {}).get("id") == 2 else "Person",
                        "office": c.get("officeName"), "status": c["status"]["value"],
                        "activatedOn": _date(c.get("activationDate"))})
        loans = {ln["id"]: ln for ln in t["loans"]["pageItems"]}
        for ln in loans.values():
            borrower = clients.get(ln["clientId"])
            if borrower is None:
                rejected.append({"fineractTenant": ft, "kind": "loan", "ref": _ref(ft, "loan", ln),
                                 "reason": f"borrower client {ln['clientId']} is not a client of tenant {ft}"})
                continue
            dp = ln["currency"]["decimalPlaces"]
            out.append({**base, "kind": "loan", "id": _ref(ft, "loan", ln), "internalId": ln["id"],
                        "clientId": _ref(ft, "client", borrower), "status": ln["status"]["value"],
                        "product": ln.get("loanProductName"), "currency": ln["currency"]["code"],
                        "limitMinor": _minor(ln.get("approvedPrincipal", ln.get("principal")), dp),
                        "drawnMinor": _minor((ln.get("summary") or {}).get("principalOutstanding"), dp),
                        "office": offices.get(borrower["id"]),
                        "submittedOn": _date(ln["timeline"]["submittedOnDate"])})
        for loan_id, gs in sorted(t.get("guarantors", {}).items(), key=lambda kv: int(kv[0])):
            ln = loans.get(int(loan_id))
            for g in gs:
                gtype = GUARANTOR_TYPES.get(g["guarantorType"]["id"], g["guarantorType"]["value"])
                if ln is None:
                    rejected.append({"fineractTenant": ft, "kind": "guarantor", "ref": f"loan {loan_id}",
                                     "reason": f"loan {loan_id} is not a loan of tenant {ft}"})
                    continue
                if gtype == "CUSTOMER":
                    who = clients.get(g["entityId"])
                    if who is None:
                        rejected.append({"fineractTenant": ft, "kind": "guarantor",
                                         "ref": f"{_ref(ft, 'loan', ln)} entity {g['entityId']}",
                                         "reason": f"guarantor client {g['entityId']} is not a client of tenant "
                                                   f"{ft}; never resolved in another tenant"})
                        continue
                    gid, gname = _ref(ft, "client", who), None
                else:
                    gname = " ".join(x for x in (g.get("firstname"), g.get("lastname")) if x)
                    gid = f"{_ref(ft, 'loan', ln)}-EXT-{(g.get('lastname') or g['id'])}".replace(" ", "")
                if not g.get("status", True):
                    rejected.append({"fineractTenant": ft, "kind": "guarantor", "ref": f"{_ref(ft, 'loan', ln)}/{gid}",
                                     "reason": "guarantor is inactive (released)"})
                    continue
                out.append({**base, "kind": "guarantor", "id": f"{_ref(ft, 'loan', ln)}/G/{gid}",
                            "loanId": _ref(ft, "loan", ln), "guarantorId": gid, "guarantorType": gtype,
                            "name": gname, "submittedOn": _date(ln["timeline"]["submittedOnDate"])})
        for grp in t.get("groups", []):
            members = []
            for m in grp.get("clientMembers", []):
                if m["id"] in clients:
                    members.append(_ref(ft, "client", clients[m["id"]]))
                else:
                    rejected.append({"fineractTenant": ft, "kind": "groupMember", "ref": f"{grp['id']}/{m['id']}",
                                     "reason": f"member {m['id']} is not a client of tenant {ft}"})
            memberships += len(members)
            out.append({**base, "kind": "group", "id": _ref(ft, "group", grp), "internalId": grp["id"],
                        "name": grp.get("name"), "office": grp.get("officeName"), "members": sorted(members),
                        "activatedOn": _date(grp.get("activationDate"))})
    order = {"client": 0, "loan": 1, "guarantor": 2, "group": 3}
    out.sort(key=lambda r: (r["tenant"], order[r["kind"]], r["id"]))
    rejected.sort(key=lambda r: (r["fineractTenant"], r["kind"], r["ref"]))
    return out, {"extractedAt": doc["extractedAt"], "rejected": rejected, "memberships": memberships}


def project(recs: list[dict], observed: str) -> Effect:
    eff = Effect()
    by = {(r["tenant"], r["kind"], r["id"]): r for r in recs}

    def env(ft: str, sid: str, day: str) -> dict:
        return {"source": SOURCE, "sourceId": sid, "version": 1, "observedAt": observed, "effectiveFrom": _ts(day),
                "run": RUN}

    def k(r, rid=None):
        return {"tenant": r["tenant"], "id": rid or r["id"]}

    for r in recs:
        ft, t = r["fineractTenant"], r["tenant"]
        if r["kind"] == "client":
            eff.nodes.append(node("Party", k(r), name=r["name"], partyType=r["partyType"],
                                  **env(ft, f"{ft}:client:{r['internalId']}", r["activatedOn"])))
        elif r["kind"] == "loan":
            eff.nodes.append(node("LoanFacility", k(r), lender=f"fineract:{ft}", office=r["office"],
                                  product=r["product"], limitMinor=r["limitMinor"], drawnMinor=r["drawnMinor"],
                                  currency=r["currency"], status=r["status"],
                                  **env(ft, f"{ft}:loan:{r['internalId']}", r["submittedOn"])))
            eff.rels.append(rel("BORROWS_UNDER", ("Party", k(r, r["clientId"])), ("LoanFacility", k(r)),
                                {"tenant": t, "source": SOURCE, "sourceId": f"{ft}:loan:{r['internalId']}:borrower",
                                 "version": 1}, role="borrower",
                                **{x: v for x, v in env(ft, "", r["submittedOn"]).items()
                                   if x not in ("source", "sourceId", "version")}))
        elif r["kind"] == "guarantor":
            e = env(ft, f"{ft}:guarantor:{r['id']}", r["submittedOn"])
            if (t, "client", r["guarantorId"]) not in by:
                eff.nodes.append(node("Party", k(r, r["guarantorId"]), name=r["name"], partyType="Person", **e))
            eff.nodes.append(node("CreditGuarantee", k(r), guarantorType=r["guarantorType"], **e))
            rest = {x: v for x, v in e.items() if x not in ("source", "sourceId", "version")}
            eff.rels.append(rel("PROVIDES_CREDIT_GUARANTEE", ("Party", k(r, r["guarantorId"])), ("CreditGuarantee", k(r)),
                                {"tenant": t, "source": SOURCE, "sourceId": f"{ft}:guarantor:{r['id']}:by",
                                 "version": 1}, **rest))
            eff.rels.append(rel("CREDIT_GUARANTEE_FOR", ("CreditGuarantee", k(r)), ("LoanFacility", k(r, r["loanId"])),
                                {"tenant": t, "source": SOURCE, "sourceId": f"{ft}:guarantor:{r['id']}:for",
                                 "version": 1}, **rest))
        elif r["kind"] == "group":
            e = env(ft, f"{ft}:group:{r['internalId']}", r["activatedOn"])
            eff.nodes.append(node("LendingGroup", k(r), name=r["name"], groupType="group", **e))
            rest = {x: v for x, v in e.items() if x not in ("source", "sourceId", "version")}
            for m in r["members"]:
                eff.rels.append(rel("MEMBER_OF_LENDING_GROUP", ("Party", k(r, m)), ("LendingGroup", k(r)),
                                    {"tenant": t, "source": SOURCE, "sourceId": f"{ft}:group:{r['internalId']}:{m}",
                                     "version": 1}, **rest))
    return eff


def exchange(raw: bytes, case: str) -> Exchange:
    recs, meta = parse(raw)
    eff = project(recs, meta["extractedAt"])
    count = {k: sum(1 for r in recs if r["kind"] == k) for k in ("client", "loan", "guarantor", "group")}
    outcome = {"tenants": {r["fineractTenant"]: r["tenant"] for r in recs},
               "accepted": count, "rejected": meta["rejected"],
               "groupMembershipsNotEvidence": meta["memberships"],
               "drawnMinorByTenant": {t: sum(r["drawnMinor"] for r in recs if r["kind"] == "loan" and r["tenant"] == t)
                                      for t in sorted({r["tenant"] for r in recs})}}
    return Exchange(normalized=[{k: v for k, v in r.items() if k != "internalId"} for r in recs], effect=eff,
                    outcome=outcome)


# ---------------------------------------------------------------- live
# What the live check creates through the API: the happy fixture's records, by externalId.
LIVE_CLIENTS = [("T62-C1", 2, "Ardent Haulage Ltd", "05 January 2026"),
                ("T62-C2", 2, "Brisk Parcel Co", "06 January 2026"),
                ("T62-C3", 1, "Mara Quill", "07 January 2026")]
LIVE_LOANS = [  # externalId, client, principal, submitted, approved, disbursed (or None), disbursed amount
    ("T62-L1", "T62-C1", "250000", "20 January 2026", "25 January 2026", "02 February 2026", "200000"),
    ("T62-L2", "T62-C2", "80000", "10 February 2026", "12 February 2026", None, None)]
LIVE_GUARANTORS = [("T62-L1", "T62-C2")]
LIVE_GROUP = ("T62-G1", "Harbour Traders Circle", "15 January 2026", ["T62-C2", "T62-C3"])
LIVE_EXTRACTED_AT = "2026-03-01T06:00:00Z"
DATES = {"locale": "en", "dateFormat": "dd MMMM yyyy"}
PRODUCT = {"name": "CF Term Loan", "shortName": "CFTL", "currencyCode": "USD", "digitsAfterDecimal": 2,
           "inMultiplesOf": 0, "principal": 100000, "minPrincipal": 1000, "maxPrincipal": 10000000,
           "numberOfRepayments": 12, "repaymentEvery": 1, "repaymentFrequencyType": 2, "interestRatePerPeriod": 1,
           "interestRateFrequencyType": 2, "amortizationType": 1, "interestType": 0,
           "interestCalculationPeriodType": 1, "transactionProcessingStrategyCode": "mifos-standard-strategy",
           "accountingRule": 1, "daysInYearType": 1, "daysInMonthType": 1, "isInterestRecalculationEnabled": False,
           "loanScheduleType": "CUMULATIVE", "holdGuaranteeFunds": False, **DATES}


def live_check(env) -> LiveResult:
    port = env.port("fineract", 8080)
    base = f"http://127.0.0.1:{port}/fineract-provider"
    auth = {"Fineract-Platform-TenantId": "default",
            "Authorization": "Basic " + base64.b64encode(b"mifos:password").decode()}  # Fineract's default demo user

    def api(method: str, path: str, body: dict | None = None):
        status, out = env.http(method, f"{base}/api/v1/{path}", body, headers=auth, timeout=120)
        if status != 200:
            raise RuntimeError(f"{method} {path}: HTTP {status} {out[:400]!r}")
        return json.loads(out)

    env.wait_for(lambda: env.http("GET", f"{base}/actuator/health")[0] == 200, 300, 3)
    ids = {}
    for ext, form, name, day in LIVE_CLIENTS:
        body = {"officeId": 1, "legalFormId": form, "externalId": ext, "active": True, "activationDate": day,
                "submittedOnDate": day, **DATES}
        if form == 2:
            body["fullname"] = name
        else:
            body["firstname"], body["lastname"] = name.split(" ", 1)
        ids[ext] = api("POST", "clients", body)["clientId"]
    product = api("POST", "loanproducts", PRODUCT)["resourceId"]
    for ext, client, principal, submitted, approved, disbursed, amount in LIVE_LOANS:
        lid = api("POST", "loans", {
            "clientId": ids[client], "productId": product, "externalId": ext, "principal": principal,
            "loanTermFrequency": 12, "loanTermFrequencyType": 2, "numberOfRepayments": 12, "repaymentEvery": 1,
            "repaymentFrequencyType": 2, "interestRatePerPeriod": 1, "amortizationType": 1, "interestType": 0,
            "interestCalculationPeriodType": 1, "transactionProcessingStrategyCode": "mifos-standard-strategy",
            "expectedDisbursementDate": disbursed or approved, "submittedOnDate": submitted, "loanType": "individual",
            **DATES})["loanId"]
        ids[ext] = lid
        api("POST", f"loans/{lid}?command=approve", {"approvedOnDate": approved, "approvedLoanAmount": principal,
                                                      "expectedDisbursementDate": disbursed or approved, **DATES})
        if disbursed:
            api("POST", f"loans/{lid}?command=disburse", {"actualDisbursementDate": disbursed,
                                                           "transactionAmount": amount, **DATES})
    for loan, guarantor in LIVE_GUARANTORS:
        api("POST", f"loans/{ids[loan]}/guarantors", {"guarantorTypeId": 1, "entityId": ids[guarantor], **DATES})
    gext, gname, gday, members = LIVE_GROUP
    api("POST", "groups", {"officeId": 1, "name": gname, "externalId": gext, "active": True, "activationDate": gday,
                           "submittedOnDate": gday, "clientMembers": [ids[m] for m in members], **DATES})
    # Read back exactly as an extract job would: the four GETs, verbatim.
    loans = api("GET", "loans?limit=1000")
    groups = api("GET", "groups?limit=1000")
    groups = groups["pageItems"] if isinstance(groups, dict) else groups
    extract = {"extractedAt": LIVE_EXTRACTED_AT, "tenants": [{
        "tenantIdentifier": "default",
        "clients": api("GET", "clients?limit=1000"),
        "loans": loans,
        "guarantors": {str(ln["id"]): api("GET", f"loans/{ln['id']}/guarantors") for ln in loans["pageItems"]},
        "groups": [api("GET", f"groups/{g['id']}?associations=clientMembers")
                   for g in groups]}]}
    raw = json.dumps(extract, indent=1).encode()
    (HERE / "live/out").mkdir(exist_ok=True)
    (HERE / "live/out/extract.json").write_bytes(raw)
    _, info = env.http("GET", f"{base}/actuator/info")
    version = json.loads(info)["git"]["commit"]["id"]["describe"]
    return LiveResult(version=version, exchange=exchange(raw, "happy"),
                      detail={"extractBytes": len(raw), "tenant": "default", "api": "/fineract-provider/api/v1",
                              "records": {"clients": len(extract["tenants"][0]["clients"]["pageItems"]),
                                          "loans": len(loans["pageItems"]), "groups": len(groups)}})


CONTRACT = Contract(
    id="T62",
    source_format="Apache Fineract REST API JSON (GET /v1/clients, /v1/loans, /v1/loans/{id}/guarantors, "
                  "/v1/groups/{id}?associations=clientMembers), verbatim, per Fineract tenant",
    ontology="lending",
    cases=[Case("happy", "fixtures/happy.json",
                "An extract captured from Fineract 1.15.0 (the live check's own records): three clients, two loans "
                "(one disbursed below its approved limit, one approved and undrawn), a customer guarantor and a "
                "group. Limits and drawn amounts become minor units; the guarantee is a separate CreditGuarantee, "
                "not added to any drawn amount."),
           Case("edge", "fixtures/edge.json",
                "README acceptance: tenant isolation and group membership. A second Fineract tenant (coop2) reuses "
                "internal ids 1 and 2: its records land in tenant K, its client without an externalId gets a "
                "tenant-qualified id, its guarantor entityId 1 resolves to coop2's own client, and a guarantor "
                "whose entityId (3) exists only in the default tenant is rejected rather than matched across "
                "tenants. An unmapped tenant (sandbox) is rejected whole. Group members (two groups) get only "
                "MEMBER_OF_LENDING_GROUP; no guarantee or control link is inferred, and the outcome counts the "
                "memberships left as non-evidence.")],
    exchange=exchange,
    live=Live(kind="service", version="1.15.0", check=live_check, compose="live/compose.yml",
              note="apache/fineract:1.15.0 with postgres:18.7-alpine; records created and read back through the "
                   "REST API (tenant default, demo user); version from /actuator/info git.commit.id.describe"),
    activation="Run the four GETs against each Fineract tenant with a read-only API user (header "
               "Fineract-Platform-TenantId), wrap the responses per tenant as in fixtures/happy.json, and map every "
               "Fineract tenant to its own Connected Finance tenant in TENANTS; unmapped tenants are rejected.",
    upstream="Apache Fineract 1.15.0 (REST API v1)",
    license="Apache-2.0",
)
