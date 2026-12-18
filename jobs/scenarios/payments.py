"""Payments and retail banking bundle (bundle code PB; no README bundle names it, so the sources are the formats these
systems emit). Run s-payments; ontology contracts/ontology/bundles/payments.yaml.

Sources in seed/fixtures/bundles/payments/:
  transfers.avro               Avro object container file of PaymentEvent (contracts/avro/payments.v1.avsc), decoded
                               by the T26 adapter: postings, and a reversal that ends its posting
  merchant_events.amqp.json    merchant change deliveries from RabbitMQ (management API JSON), consumed by the T28
                               adapter: deduplicated by eventId, so the redelivered PB-EV-3 commits once
  institutions.csv, accounts.csv, parties.csv, cases.csv, merchants.csv, merchant_owners.csv, settlement_tokens.csv,
  crm_clients.csv, advisors.csv, phone_tokens.csv, defaults.csv           CSV extracts (core banking, CRM, acquiring)
  aml_alerts.json, scam_reports.json, consents.json, trusts.json, applications.json   JSON extracts

Scenarios: S10 (AML investigation assembly), S11 (merchant collusion), S12 (scam proceeds tracing), S15 (household
service and referrals), S33 (synthetic identity detection).
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from adapters.T26_avro.contract import decode, ended
from adapters.T28_rabbitmq.contract import consume
from adapters.T28_rabbitmq.contract import parse as parse_amqp
from jobs.scenarios.harness import Bundle, Comparator, rows

TENANT = "N"
OBSERVED = "2026-06-30T00:00:00Z"
B = "payments"


def _env(run: str, source: str, source_id: str, effective_from: str, **extra) -> dict:
    return {"tenant": TENANT, "source": source, "sourceId": source_id, "version": 1, "observedAt": OBSERVED,
            "effectiveFrom": effective_from, "run": run, **extra}


def _csv(path: Path) -> list[dict]:
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def _rel(run: str, source: str, frm: str, to: str, effective_from: str, sid: str | None = None, **extra) -> dict:
    return _env(run, source, sid or f"{frm}>{to}", effective_from, fromId=frm, toId=to, **extra)


def prepare(fx: Path, run: str) -> dict[str, list[dict]]:
    t: dict[str, list[dict]] = {}
    j = lambda name: json.loads((fx / name).read_text())

    # ---------- core banking: institutions, parties, accounts, transfers (T26), cases ----------
    t["payment_institutions"] = rows(B, "payment_institutions", [
        _env(run, "core-banking", r["id"], "2020-01-01T00:00:00Z", id=r["id"], name=r["name"], country=r["country"])
        for r in _csv(fx / "institutions.csv")])
    t["pb_parties"] = rows(B, "pb_parties", [
        _env(run, "crm", r["id"], r["since"], id=r["id"], name=r["name"], partyType=r["partyType"])
        for r in _csv(fx / "parties.csv")])
    accounts = _csv(fx / "accounts.csv")
    t["pb_accounts"] = rows(B, "pb_accounts", [_env(run, "core-banking", a["id"], a["openedAt"], id=a["id"])
                                               for a in accounts])
    t["rel_pb_account_at"] = rows(B, "rel_pb_account_at", [
        _rel(run, "core-banking", a["id"], a["institution"], a["openedAt"]) for a in accounts])
    t["rel_pb_holds"] = rows(B, "rel_pb_holds", [
        _rel(run, "core-banking", a["holder"], a["id"], a["openedAt"]) for a in accounts if a["holder"]])
    t["rel_pb_advised_by"] = rows(B, "rel_pb_advised_by", [
        _rel(run, "crm", a["id"], a["advisor"], a["openedAt"]) for a in accounts if a["advisor"]])

    events, meta = decode((fx / "transfers.avro").read_bytes())
    if meta["rejected"]:
        raise ValueError(f"transfers.avro: events the v1 reader cannot resolve: {meta['rejected']}")
    until = ended(events)
    pay = []
    for e in events:
        posted = e["type"] == "payment_posted"
        pay.append({"tenant": e["tenant"], "source": e["source"], "sourceId": e["sourceId"], "version": e["version"],
                    "observedAt": e["observedAt"], "effectiveFrom": e["effectiveFrom"],
                    "effectiveTo": until.get(e["sourceId"]) if posted else None, "run": run, "id": e["sourceId"],
                    "eventId": e["eventId"], "type": e["type"], "amountMinor": e["amountMinor"],
                    "currency": e["currency"],
                    # postings link the accounts; a reversal only supersedes its posting
                    "payerId": e["payer"] if posted else None, "payeeId": e["payee"] if posted else None,
                    "prevVersion": e["version"] - 1 if e["version"] > 1 else None})
    t["pb_payments"] = rows(B, "pb_payments", pay)

    cases = _csv(fx / "cases.csv")
    t["pb_cases"] = rows(B, "pb_cases", [
        _env(run, "case-management", c["caseId"], c["confirmedAt"], id=c["caseId"], confirmedAt=c["confirmedAt"])
        for c in cases])
    t["rel_pb_confirmed"] = rows(B, "rel_pb_confirmed", [
        _rel(run, "case-management", c["account"], c["caseId"], c["knownAt"], knownAt=c["knownAt"]) for c in cases])

    # ---------- S10 alerts, S12 scam reports ----------
    alerts = j("aml_alerts.json")["alerts"]
    t["aml_alerts"] = rows(B, "aml_alerts", [
        _env(run, "transaction-monitoring", a["id"], a["raisedAt"], id=a["id"], scope=a.get("scope"), rule=a["rule"],
             raisedAt=a["raisedAt"], status=a["status"]) for a in alerts])
    t["rel_pb_aml_alert_on"] = rows(B, "rel_pb_aml_alert_on", [
        _rel(run, "transaction-monitoring", a["id"], a["account"], a["raisedAt"]) for a in alerts])
    reports = j("scam_reports.json")["reports"]
    t["scam_reports"] = rows(B, "scam_reports", [
        _env(run, "fraud-reporting", r["id"], r["reportedAt"], id=r["id"], scope=r.get("scope"),
             reportedAt=r["reportedAt"], channel=r["channel"]) for r in reports])
    t["rel_pb_reports_payment"] = rows(B, "rel_pb_reports_payment", [
        _env(run, "fraud-reporting", f"{r['id']}>{r['payment']['sourceId']}", r["reportedAt"], fromId=r["id"],
             paymentSource=r["payment"]["source"], paymentSourceId=r["payment"]["sourceId"],
             paymentVersion=r["payment"]["version"]) for r in reports])

    # ---------- S11 merchants: master data, owners, tokens, change events (T28) ----------
    merchants = _csv(fx / "merchants.csv")
    t["merchants"] = rows(B, "merchants", [
        _env(run, "acquiring", m["id"], m["onboardedAt"], id=m["id"], scope=m["scope"] or None, name=m["name"],
             registrationNo=m["registrationNo"], status=m["status"], onboardedAt=m["onboardedAt"],
             terminatedAt=m["terminatedAt"] or None) for m in merchants])
    t["settlement_tokens"] = rows(B, "settlement_tokens", [
        _env(run, "acquiring", k["id"], k["since"], id=k["id"], kind=k["kind"], pooled=k["pooled"] == "true")
        for k in _csv(fx / "settlement_tokens.csv")])
    t["rel_pb_beneficial_owner_of"] = rows(B, "rel_pb_beneficial_owner_of", [
        _rel(run, "acquiring", o["owner"], o["merchant"], o["since"], stakeBps=int(o["stakeBps"]))
        for o in _csv(fx / "merchant_owners.csv")])
    committed, _ = consume(parse_amqp((fx / "merchant_events.amqp.json").read_bytes()))
    t["rel_pb_settles_to"] = rows(B, "rel_pb_settles_to", [
        {**_rel(run, "amqp", d["merchant"], d["payoutToken"], d["changedAt"], sid=d["eventId"], eventId=d["eventId"]),
         "observedAt": d["changedAt"]} for d in committed])

    # ---------- S15 CRM addresses, consents, trusts, advisors ----------
    crm = _csv(fx / "crm_clients.csv")
    t["postal_addresses"] = rows(B, "postal_addresses", [
        _env(run, "crm", a, "2025-01-01T00:00:00Z", id=a, line=line, postcode=pc)
        for a, line, pc in sorted({(c["addressId"], c["line"], c["postcode"]) for c in crm})])
    t["rel_pb_resides_at"] = rows(B, "rel_pb_resides_at", [
        _rel(run, "crm", c["client"], c["addressId"], "2025-01-01T00:00:00Z") for c in crm])
    t["rel_pb_household_consent"] = rows(B, "rel_pb_household_consent", [
        _rel(run, "consent-registry", p["grantor"], p["grantee"], p["grantedAt"], sid=p["id"], purpose=p["purpose"],
             effectiveTo=p["expiresAt"]) for p in j("consents.json")["permissions"]])
    trusts = j("trusts.json")["trusts"]
    t["client_trusts"] = rows(B, "client_trusts", [
        _env(run, "trust-register", x["id"], x["since"], id=x["id"], scope=x.get("scope"), name=x["name"])
        for x in trusts])
    t["rel_pb_trust_role"] = rows(B, "rel_pb_trust_role", [
        _rel(run, "trust-register", r["party"], x["id"], x["since"], role=r["role"])
        for x in trusts for r in x["roles"]])
    t["rel_pb_trust_holds"] = rows(B, "rel_pb_trust_holds", [
        _rel(run, "trust-register", x["id"], a, x["since"]) for x in trusts for a in x["accounts"]])
    t["wealth_advisors"] = rows(B, "wealth_advisors", [
        _env(run, "crm", a["id"], "2025-01-01T00:00:00Z", id=a["id"], name=a["name"], team=a["team"])
        for a in _csv(fx / "advisors.csv")])

    # ---------- S33 applications, phone tokens, defaults ----------
    apps = j("applications.json")["applications"]
    t["credit_applications"] = rows(B, "credit_applications", [
        _env(run, "origination", a["id"], a["appliedAt"], id=a["id"], scope=a.get("scope"), appliedAt=a["appliedAt"],
             thinFile=a["thinFile"], product=a["product"]) for a in apps])
    t["rel_pb_applied_for"] = rows(B, "rel_pb_applied_for", [
        _rel(run, "origination", a["applicant"], a["id"], a["appliedAt"]) for a in apps])
    t["rel_pb_gave_phone"] = rows(B, "rel_pb_gave_phone", [
        _rel(run, "origination", a["id"], ph, a["appliedAt"]) for a in apps for ph in a["phones"]])
    t["phone_tokens"] = rows(B, "phone_tokens", [
        _env(run, "origination", p["id"], "2025-01-01T00:00:00Z", id=p["id"],
             businessContact=p["businessContact"] == "true", recycledAt=p["recycledAt"] or None)
        for p in _csv(fx / "phone_tokens.csv")])
    defaults = _csv(fx / "defaults.csv")
    t["credit_defaults"] = rows(B, "credit_defaults", [
        _env(run, "collections", d["id"], d["recordedAt"], id=d["id"], scope=d["scope"] or None, kind=d["kind"],
             defaultedAt=d["defaultedAt"], lossMinor=int(d["lossMinor"]), currency=d["currency"]) for d in defaults])
    t["rel_pb_booked_default"] = rows(B, "rel_pb_booked_default", [
        _rel(run, "collections", d["application"], d["id"], d["recordedAt"]) for d in defaults])
    return t


# ---------- shared helpers ----------
def _visible(row: dict, scopes: list[str]) -> bool:
    return row.get("scope", "") in ("", *scopes)


def _items_compare(cases: dict, items) -> dict:
    """Per method: truth items found and false items reported, over the four cases."""
    out = {}
    for m in ("graph", "baseline"):
        found = false = 0
        for c in cases.values():
            truth, got = set(items(c["truth"])), set(items(c[m]))
            found += len(truth & got)
            false += len(got - truth)
        out[m] = {"found": found, "false": false}
    return out


def _tup(xs) -> list[tuple]:
    return [tuple(x) if isinstance(x, list) else x for x in xs]


# ---------- S10 · AML investigation assembly ----------
def s10_graph(ctx, p: dict) -> dict:
    out = ctx.tool("pb_aml_network", tenant=TENANT, alertId=p["alertId"], asOf=p["asOf"], scopes=p["scopes"])
    if not out:
        return {"visible": False}
    links = {"alert": [], "case": []}
    for r in out:
        if r["kind"]:
            links[r["kind"]].append([r["linkId"], r["via"], r["transfers"], r["amountMinor"]])
    return {"visible": True, "alerts": sorted(links["alert"]), "cases": sorted(links["case"])}


def s10_baseline(t: dict, p: dict) -> dict:
    """Current tooling: one case per alert, linked only to other alerts and reviewed cases on the same subject account,
    as the case system shows them today (no transfer network, no as-of). Alert scopes are honoured."""
    alerts = {a["id"]: a for a in t["aml_alerts"] if _visible(a, p["scopes"])}
    if p["alertId"] not in alerts:
        return {"visible": False}
    subject = {r["fromId"]: r["toId"] for r in t["rel_pb_aml_alert_on"]}
    acc = subject[p["alertId"]]
    others = sorted([a, acc, 0, 0] for a in alerts if a != p["alertId"] and subject.get(a) == acc)
    cases = sorted([r["toId"], acc, 0, 0] for r in t["rel_pb_confirmed"] if r["fromId"] == acc)
    return {"visible": True, "alerts": others, "cases": cases}


def s10_compare(cases: dict) -> dict:
    """README: 'Compare ... duplicate cases and missed links'. found: true links (other alerts that would open a
    duplicate case, prior reviewed cases) a method surfaces; false: links it reports that are not true as of the
    alert."""
    return _items_compare(cases, lambda a: [(x[0], x[1]) for x in a.get("alerts", []) + a.get("cases", [])])


# ---------- S11 · Merchant collusion ----------
def s11_graph(ctx, p: dict) -> dict:
    out = ctx.tool("pb_merchant_reappearance", tenant=TENANT, merchantId=p["merchantId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    if not out:
        return {"visible": False}
    return {"visible": True, "matches": sorted({r["terminated"] for r in out if r["terminated"]})}


def s11_baseline(t: dict, p: dict) -> dict:
    """Exact merchant-ID matching: the applicant's registration number against the terminated-merchant list as it
    stands today. Merchant scopes are honoured."""
    ms = {m["id"]: m for m in t["merchants"] if _visible(m, p["scopes"])}
    me = ms.get(p["merchantId"])
    if me is None:
        return {"visible": False}
    return {"visible": True, "matches": sorted(m["id"] for m in ms.values() if m["id"] != me["id"]
                                               and m["status"] == "terminated"
                                               and m["registrationNo"] == me["registrationNo"])}


def s11_compare(cases: dict) -> dict:
    """README: 'confirmed repeat entities per review'. found: true repeat entities posted to review; false: candidates
    that are not repeat entities as of the review."""
    return _items_compare(cases, lambda a: a.get("matches", []))


# ---------- S12 · Scam proceeds tracing ----------
def s12_graph(ctx, p: dict) -> dict:
    out = ctx.tool("pb_scam_onward_paths", tenant=TENANT, reportId=p["reportId"], asOf=p["asOf"], scopes=p["scopes"])
    if not out:
        return {"visible": False}
    leads = [{"account": r["account"], "institution": r["institution"], "hops": r["hops"], "path": r["path"]}
             for r in out if r["account"]]
    return {"visible": True, "leads": sorted(leads, key=lambda x: (x["hops"], x["path"]))}


def s12_baseline(t: dict, p: dict) -> dict:
    """Statement review of the beneficiary account: every outgoing transfer it made on or after the day the scam
    payment arrived, any currency, reversals netted out, one hop. The fraud case tooling honours report scopes."""
    reports = {r["id"]: r for r in t["scam_reports"] if _visible(r, p["scopes"])}
    if p["reportId"] not in reports:
        return {"visible": False}
    link = next(r for r in t["rel_pb_reports_payment"] if r["fromId"] == p["reportId"])
    pays = t["pb_payments"]
    scam = next(x for x in pays if x["sourceId"] == link["paymentSourceId"] and x["version"] == link["paymentVersion"])
    inst = {r["fromId"]: r["toId"] for r in t["rel_pb_account_at"]}
    leads = [{"account": x["payeeId"], "institution": inst.get(x["payeeId"]), "hops": 1, "path": [x["id"]]}
             for x in pays if x["payerId"] == scam["payeeId"] and x["effectiveTo"] == ""
             and x["effectiveFrom"][:10] >= scam["effectiveFrom"][:10]]
    return {"visible": True, "leads": sorted(leads, key=lambda x: (x["hops"], x["path"]))}


def s12_compare(cases: dict) -> dict:
    """README: 'time to first actionable lead and actual incremental recovery'. found: true onward recipients (with the
    path) a method hands to the recovery desk; false: recipients it names that recall cannot reach (wrong order,
    other currency, not yet happened)."""
    return _items_compare(cases, lambda a: [(x["account"], tuple(x["path"])) for x in a.get("leads", [])])


# ---------- S15 · Household service and referrals ----------
def s15_graph(ctx, p: dict) -> dict:
    out = ctx.tool("pb_household_view", tenant=TENANT, clientId=p["clientId"], purpose=p["purpose"], asOf=p["asOf"],
                   scopes=p["scopes"])
    members = sorted({r["member"] for r in out})
    accounts = sorted({r["account"] for r in out if r["account"]})
    advisors = sorted({r["advisor"] for r in out if r["advisor"]})
    return {"members": members, "accounts": accounts, "advisors": advisors, "duplicateOutreach": len(advisors) > 1}


def s15_baseline(t: dict, p: dict) -> dict:
    """CRM grouping: the household is every client at the client's address; accounts are those each member holds
    directly (the CRM does not see trusts); advisors are the accounts' advisors. The CRM has no consent purposes or
    expiry, so the address stands in for consent."""
    addr = {r["fromId"]: r["toId"] for r in t["rel_pb_resides_at"]}
    members = sorted(c for c, a in addr.items() if a == addr.get(p["clientId"])) or [p["clientId"]]
    accounts = sorted(r["toId"] for r in t["rel_pb_holds"] if r["fromId"] in members)
    advisors = sorted({r["toId"] for r in t["rel_pb_advised_by"] if r["fromId"] in accounts})
    return {"members": members, "accounts": accounts, "advisors": advisors, "duplicateOutreach": len(advisors) > 1}


def s15_compare(cases: dict) -> dict:
    """README: 'duplicate contacts, completed reviews and opt-outs'. found: household members a method rightly serves
    together; false: members served without a permission in force for the purpose (a consent breach)."""
    return _items_compare(cases, lambda a: a.get("members", []))


# ---------- S33 · Synthetic identity detection ----------
def s33_graph(ctx, p: dict) -> dict:
    out = ctx.tool("pb_synthetic_identity", tenant=TENANT, applicationId=p["applicationId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    if not out:
        return {"visible": False}
    via = sorted([r["token"], r["priorApplicant"], r["defaultId"]] for r in out if r["token"])
    return {"visible": True, "flag": bool(via), "via": via}


def s33_baseline(t: dict, p: dict) -> dict:
    """Simple fragment counts: flag when any other application that gave the same phone token has a default, whenever
    it happened; no recycling windows, no business-line exclusion, no as-of. Restricted defaults stay hidden."""
    apps = {a["id"]: a for a in t["credit_applications"] if _visible(a, p["scopes"])}
    if p["applicationId"] not in apps:
        return {"visible": False}
    phones: dict[str, set[str]] = {}
    for r in t["rel_pb_gave_phone"]:
        phones.setdefault(r["fromId"], set()).add(r["toId"])
    applicant = {r["toId"]: r["fromId"] for r in t["rel_pb_applied_for"]}
    defaults = {d["id"] for d in t["credit_defaults"] if _visible(d, p["scopes"])}
    via = sorted([ph, applicant[r["fromId"]], r["toId"]] for r in t["rel_pb_booked_default"]
                 if r["toId"] in defaults and r["fromId"] != p["applicationId"] and r["fromId"] in apps
                 for ph in phones.get(r["fromId"], set()) & phones.get(p["applicationId"], set()))
    return {"visible": True, "flag": bool(via), "via": via}


def s33_compare(cases: dict) -> dict:
    """README: 'attributable fraud loss per booked cohort at equal approvals' needs booked outcomes the fixture does
    not have. Proxy: found: true reuse links to earlier bust-outs; false: links that are recycled numbers, shared
    business lines or defaults not yet known."""
    return _items_compare(cases, lambda a: [tuple(x) for x in a.get("via", [])])


BUNDLE = Bundle(name=B, prepare=prepare)
COMPARATORS = {
    "S10": Comparator(
        "S10", graph=s10_graph, baseline=s10_baseline, compare=s10_compare, required=["T26"],
        note="Transfers as Avro events through T26 plus alert and case extracts. The graph groups an alert with other "
             "alerts and reviewed cases reachable through transfers in the 30 days before it, summarised per account; "
             "the current one-alert-one-case tooling sees only the subject account. Investigator minutes per case "
             "and the authorised expansion to individual transactions (README approach) are not measured.",
        method={"graph": "pb_aml_network: subject account and transfer counterparties in the 30 days before the "
                         "alert, other alerts and cases known by asOf, scopes",
                "baseline": "current tooling: alerts and reviewed cases on the same subject account, current state"}),
    "S11": Comparator(
        "S11", graph=s11_graph, baseline=s11_baseline, compare=s11_compare, required=["T28"],
        note="Merchant master and owner CSV extracts plus merchant change events consumed through T28 (a redelivered "
             "event commits once). The graph matches a new storefront to a merchant terminated by asOf through a "
             "non-pooled settlement token corroborated by a shared beneficial owner; exact registration-number "
             "matching misses the new company and flags a store moved before its predecessor's termination. "
             "Onboarding delay is not measured.",
        method={"graph": "pb_merchant_reappearance: shared non-pooled settlement token + shared beneficial owner, "
                         "terminated by asOf, scopes",
                "baseline": "exact merchant-ID matching: registration number against today's terminated list"}),
    "S12": Comparator(
        "S12", graph=s12_graph, baseline=s12_baseline, compare=s12_compare, required=["T26"],
        note="Transfers and a reversal as Avro events through T26, scam reports as JSON. The graph follows onward "
             "transfers up to three hops with ascending timestamps, the scam payment's currency and reversals ended; "
             "a one-hop statement review finds the first hop only and names transfers recall cannot reach. Recovered "
             "amounts and pooled-fund attribution are not modelled.",
        method={"graph": "pb_scam_onward_paths: up to 3 hops, ascending timestamps, same currency, in force at asOf, "
                         "scopes",
                "baseline": "statement review: the beneficiary's outgoing transfers from the scam day on, one hop"}),
    "S15": Comparator(
        "S15", graph=s15_graph, baseline=s15_baseline, compare=s15_compare, required=[],
        note="CRM, consent registry, trust register and advisor extracts (CSV/JSON). The graph serves a household only "
             "through permissions in force for the purpose (expiry and purpose kept on each permission) and reaches "
             "trust accounts and their advisors; CRM address grouping pulls in a lodger and misses relatives at "
             "other addresses. Completed reviews and opt-outs are not simulated.",
        method={"graph": "pb_household_view: client + grantors of a permission for the purpose in force at asOf; "
                         "direct and visible-trust accounts; advisors",
                "baseline": "CRM grouping: clients at the same address, directly held accounts"}),
    "S33": Comparator(
        "S33", graph=s33_graph, baseline=s33_baseline, compare=s33_compare, required=[],
        note="Origination, phone token and collections extracts (JSON/CSV). The graph links a thin-file application to "
             "earlier bust-outs through a shared phone token, excluding recycled numbers, shared business lines and "
             "defaults not yet recorded; simple fragment counts flag all three. Loss per booked cohort, boosted trees "
             "and disparate-error tests (README) are not run on this fixture.",
        method={"graph": "pb_synthetic_identity: shared phone token, prior application, bust-out known by asOf; "
                         "recycling and business lines excluded; scopes",
                "baseline": "simple counts: any application sharing a phone token that has a default"}),
}
