"""Supervision bundle (README fixture bundle: versioned JSON filings with reporter, counterparty, predecessor,
reportDate and revision; "A corrected filing supersedes the old record without losing history"). Run s-supervision;
ontology contracts/ontology/bundles/supervision.yaml (bundle code SV).

Sources in seed/fixtures/bundles/supervision/:
  register.json         parties with their identifiers (LEI, national register number, BIC), restricted scopes,
                        trading names with dated licensee periods, appointed representatives, the firm's customers
                        and open review cases
  ownership.json        dated control evidence: versioned ownership assertions (core OwnershipAssertion, architecture B)
  filings/*.json        versioned supervisory filings, one file per revision (predecessor = the revision corrected)
  lifecycle.cdm.jsonl   FINOS CDM BusinessEvents from the trade repository, read by the T54 adapter's own parser
  trade_reports.json    trade reports as each counterparty submitted them
  sanctions_lists.json  sanctions list updates with the verified screening feed's matches
  complaints.jsonl      consumer complaints; the narrative is redacted here and the raw text is never loaded

Core Party and OwnershipAssertion are loaded from bundle tables (sv_parties, sv_ownership), not redefined.
Scenarios: S08 (cross-firm exposure), S27 (trade reporting quality), S37 (sanctions change impact), S39 (complaint
clusters).
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from adapters.T54_cdm.contract import lifecycle, parse
from jobs.scenarios.harness import Bundle, Comparator, rows

B = "supervision"
TENANT = "N"
REGISTER = "sv-register"


def _z(day: str) -> str:
    return day if "T" in day else f"{day}T00:00:00Z"


def _env(run: str, source: str, sid: str, at: str, eff: str | None = None, **extra) -> dict:
    return {"tenant": TENANT, "source": source, "sourceId": sid, "version": 1, "observedAt": _z(at),
            "effectiveFrom": _z(eff or at), "run": run, **extra}


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
NAME = re.compile(r"([Nn]ame is )[A-Z][a-z]+(?: [A-Z][a-z]+)*")
NUMBER = re.compile(r"\d[\d ]{4,}\d")


def redact(text: str) -> str:
    """Remove what identifies the complainant: e-mail addresses, self-introduced names, long numbers (accounts,
    phone numbers, references). Brand and intermediary names stay: they are the supervisory evidence."""
    return NUMBER.sub("[NUMBER]", NAME.sub(r"\1[NAME]", EMAIL.sub("[EMAIL]", text)))


def prepare(fixtures: Path, run: str) -> dict[str, list[dict]]:
    reg = json.loads((fixtures / "register.json").read_text())
    t: dict[str, list[dict]] = {}
    acc: dict[str, list[dict]] = {k: [] for k in (
        "sv_parties", "reported_identifiers", "rel_identifies_reported_identifier_party", "sv_ownership",
        "supervisory_filings", "filed_exposures", "rel_filed_by_supervisory_filing_party",
        "rel_supersedes_supervisory_filing", "rel_contains_exposure_supervisory_filing_filed_exposure",
        "rel_reported_as_filed_exposure_reported_identifier", "cdm_lifecycle_events", "cdm_trades",
        "rel_cdm_before_cdm_lifecycle_event_cdm_trade", "rel_cdm_after_cdm_lifecycle_event_cdm_trade",
        "rel_cdm_succeeds_cdm_trade_cdm_trade", "rel_cdm_counterparty_cdm_trade_reported_identifier",
        "trade_report_submissions", "rel_report_submitted_by_trade_report_submission_reported_identifier",
        "rel_report_names_other_trade_report_submission_reported_identifier",
        "rel_reports_trade_trade_report_submission_cdm_trade", "sanctions_listings",
        "rel_screen_match_sanctions_listing_party", "bank_customers", "rel_customer_is_bank_customer_party",
        "sanctions_review_cases", "rel_case_for_sanctions_review_case_bank_customer", "trading_brands",
        "rel_brand_of_trading_brand_party", "rel_appointed_representative_of_party_party", "consumer_complaints",
        "rel_about_brand_consumer_complaint_trading_brand", "rel_via_broker_consumer_complaint_party")}

    # ---- register: parties and the identifiers they are reported under ----
    ident_party: dict[str, str] = {}
    for p in reg["parties"]:
        acc["sv_parties"].append(_env(run, REGISTER, p["id"], p["since"], id=p["id"], name=p["name"],
                                      partyType=p["partyType"]))
        for i in p["identifiers"]:
            iid = f"{i['scheme']}:{i['value']}"
            ident_party[iid] = p["id"]
            acc["reported_identifiers"].append(_env(run, REGISTER, iid, i["since"], id=iid, scheme=i["scheme"],
                                                    value=i["value"], scope=p.get("restrictedScope")))
            acc["rel_identifies_reported_identifier_party"].append(
                _env(run, REGISTER, f"{iid}>{p['id']}", i["since"], fromId=iid, toId=p["id"]))
    scope_of = {p["id"]: p.get("restrictedScope") for p in reg["parties"]}
    unresolved: set[str] = set()

    def ident(i: dict, at: str) -> str:
        iid = f"{i['scheme']}:{i['value']}"
        if iid not in ident_party and iid not in unresolved:  # kept, never guessed: no IDENTIFIES edge
            unresolved.add(iid)
            acc["reported_identifiers"].append(_env(run, "reported", iid, at, id=iid, scheme=i["scheme"],
                                                    value=i["value"]))
        return iid

    # ---- dated control evidence (core OwnershipAssertion) ----
    own = json.loads((fixtures / "ownership.json").read_text())["assertions"]
    docs = {(a["id"], a["version"]): a["docId"] for a in own}
    for a in own:
        prev = a.get("supersedesVersion")
        acc["sv_ownership"].append({
            "tenant": TENANT, "source": REGISTER, "sourceId": a["id"], "version": a["version"],
            "observedAt": a["observedAt"], "effectiveFrom": a["effectiveFrom"], "run": run, "id": a["id"],
            "stakeBps": a["stakeBps"], "verifiedControl": a["verifiedControl"], "docId": a["docId"],
            "supersedesDocId": docs.get((a["id"], prev)), "ownerId": a["owner"], "ownedId": a["owned"],
            "prevVersion": prev})

    # ---- versioned filings: each revision is a node; a correction SUPERSEDES its predecessor ----
    for f in sorted((fixtures / "filings").glob("*.json")):
        d = json.loads(f.read_text())
        rid, at = f"{d['filingId']}.r{d['revision']}", d["submittedAt"]
        acc["supervisory_filings"].append(_env(run, "filing", rid, at, id=rid, filingId=d["filingId"],
                                               reportDate=d["reportDate"], revision=d["revision"], submittedAt=at))
        rep = ident_party[ident(d["reporter"], at)]
        acc["rel_filed_by_supervisory_filing_party"].append(_env(run, "filing", f"{rid}>reporter", at, fromId=rid,
                                                                 toId=rep))
        if d.get("predecessor"):
            acc["rel_supersedes_supervisory_filing"].append(_env(run, "filing", f"{rid}>{d['predecessor']}", at,
                                                                 fromId=rid, toId=d["predecessor"]))
        for e in d["exposures"]:
            eid = f"{rid}.{e['line']}"
            iid = ident(e["counterparty"], at)
            acc["filed_exposures"].append(_env(run, "filing", eid, at, id=eid, amountMinor=e["amountMinor"],
                                               currency=d["currency"], exposureType=e["exposureType"],
                                               reportedScheme=e["counterparty"]["scheme"],
                                               reportedValue=e["counterparty"]["value"],
                                               scope=scope_of.get(ident_party.get(iid))))
            acc["rel_contains_exposure_supervisory_filing_filed_exposure"].append(
                _env(run, "filing", f"{rid}>{eid}", at, fromId=rid, toId=eid))
            acc["rel_reported_as_filed_exposure_reported_identifier"].append(
                _env(run, "filing", f"{eid}>{iid}", at, fromId=eid, toId=iid))

    # ---- CDM lifecycle through the T54 adapter ----
    events, _ = parse((fixtures / "lifecycle.cdm.jsonl").read_bytes())
    eff, _ = lifecycle(events, tenant=TENANT, run=run, source="cdm")
    node_table = {"CdmLifecycleEvent": "cdm_lifecycle_events", "CdmTrade": "cdm_trades"}
    for n in eff.nodes:
        if n["label"] in node_table:
            acc[node_table[n["label"]]].append({**n["key"], **n["props"]})
        elif n["key"]["id"] not in ident_party:
            ident({"scheme": n["props"]["scheme"], "value": n["props"]["value"]}, n["props"]["observedAt"])
    rel_table = {"CDM_BEFORE": "rel_cdm_before_cdm_lifecycle_event_cdm_trade",
                 "CDM_AFTER": "rel_cdm_after_cdm_lifecycle_event_cdm_trade",
                 "CDM_SUCCEEDS": "rel_cdm_succeeds_cdm_trade_cdm_trade",
                 "CDM_COUNTERPARTY": "rel_cdm_counterparty_cdm_trade_reported_identifier"}
    for r in eff.rels:
        acc[rel_table[r["type"]]].append({**r["key"], **r["props"], "fromId": r["from"]["key"]["id"],
                                          "toId": r["to"]["key"]["id"]})
    trades = {n["key"]["id"] for n in eff.nodes if n["label"] == "CdmTrade"}

    # ---- trade reports ----
    for s in json.loads((fixtures / "trade_reports.json").read_text())["reports"]:
        sid, at = s["submissionId"], s["submittedAt"]
        acc["trade_report_submissions"].append(_env(run, "trade-repository", sid, at, id=sid, uti=s["uti"],
                                                    action=s["action"], reportDate=at[:10], submittedAt=at,
                                                    scope=s.get("scope")))
        pairs = (("reportingCounterparty", "rel_report_submitted_by_trade_report_submission_reported_identifier"),
                 ("otherCounterparty", "rel_report_names_other_trade_report_submission_reported_identifier"))
        for col, key in pairs:
            iid = ident(s[col], at)
            acc[key].append(_env(run, "trade-repository", f"{sid}>{col}", at, fromId=sid, toId=iid))
        if s["uti"] in trades:
            acc["rel_reports_trade_trade_report_submission_cdm_trade"].append(
                _env(run, "trade-repository", f"{sid}>{s['uti']}", at, fromId=sid, toId=s["uti"]))

    # ---- sanctions list updates and the screening feed's matches ----
    for v in json.loads((fixtures / "sanctions_lists.json").read_text())["versions"]:
        at = v["publishedAt"]
        for e in v["added"]:
            acc["sanctions_listings"].append(_env(run, "sanctions-list", e["entryId"], at, id=e["entryId"],
                                                  listVersion=v["listVersion"], listedName=e["listedName"],
                                                  publishedAt=at))
            for m in e["matches"]:
                acc["rel_screen_match_sanctions_listing_party"].append(
                    _env(run, "screening", f"{e['entryId']}>{m['partyId']}", at, fromId=e["entryId"],
                         toId=m["partyId"], confidence=m["confidence"], method=m["method"]))
    for c in reg["customers"]:
        acc["bank_customers"].append(_env(run, "crm", c["id"], c["since"], id=c["id"], segment=c["segment"],
                                          scope=c.get("scope")))
        acc["rel_customer_is_bank_customer_party"].append(_env(run, "crm", f"{c['id']}>{c['partyId']}", c["since"],
                                                               fromId=c["id"], toId=c["partyId"]))
    for rc in reg["reviewCases"]:
        acc["sanctions_review_cases"].append(_env(run, "case-system", rc["id"], rc["openedAt"], id=rc["id"],
                                                  status=rc["status"], openedAt=rc["openedAt"], reason=rc["reason"]))
        acc["rel_case_for_sanctions_review_case_bank_customer"].append(
            _env(run, "case-system", f"{rc['id']}>{rc['customerId']}", rc["openedAt"], fromId=rc["id"],
                 toId=rc["customerId"]))

    # ---- licensed-firm register: dated trading names and appointed representatives ----
    brand_by_name = {}
    for b in reg["brands"]:
        brand_by_name[_norm(b["brandName"])] = b["id"]
        first = min(p["recordedAt"] for p in b["periods"])
        acc["trading_brands"].append(_env(run, REGISTER, b["id"], first, id=b["id"], brandName=b["brandName"],
                                          normalizedName=_norm(b["brandName"])))
        for p in b["periods"]:
            acc["rel_brand_of_trading_brand_party"].append(
                _env(run, REGISTER, f"{b['id']}>{p['licensee']}@{p['from']}", p["recordedAt"], p["from"],
                     fromId=b["id"], toId=p["licensee"], effectiveTo=_z(p["to"]) if p["to"] else None))
    for a in reg["appointments"]:
        acc["rel_appointed_representative_of_party_party"].append(
            _env(run, REGISTER, f"{a['broker']}>{a['principal']}@{a['from']}", a["recordedAt"], a["from"],
                 fromId=a["broker"], toId=a["principal"], effectiveTo=_z(a["to"]) if a["to"] else None))
    party_by_name = {_norm(p["name"]): p["id"] for p in reg["parties"]}

    # ---- complaints: exact register-name resolution, redacted text only ----
    for line in (fixtures / "complaints.jsonl").read_text().splitlines():
        c = json.loads(line)
        cid, at = c["complaintId"], c["receivedAt"]
        acc["consumer_complaints"].append(_env(run, "complaints", cid, at, id=cid, receivedAt=at,
                                               product=c["product"], redactedText=redact(c["narrative"]),
                                               scope=c.get("scope")))
        if c.get("brand") and _norm(c["brand"]) in brand_by_name:
            acc["rel_about_brand_consumer_complaint_trading_brand"].append(
                _env(run, "complaints", f"{cid}>brand", at, fromId=cid, toId=brand_by_name[_norm(c["brand"])]))
        if c.get("intermediary") and _norm(c["intermediary"]) in party_by_name:
            acc["rel_via_broker_consumer_complaint_party"].append(
                _env(run, "complaints", f"{cid}>broker", at, fromId=cid,
                     toId=party_by_name[_norm(c["intermediary"])]))

    for k, recs in acc.items():
        t[k] = rows(B, k, recs)
    return t


# ---------- helpers over source rows (baselines) ----------
def _visible(r: dict, scopes: list[str]) -> bool:
    return r.get("scope", "") in ("", *scopes)


def _by(rows_: list[dict], key: str = "id") -> dict[str, dict]:
    return {r[key]: r for r in rows_}


def _missed_extra(cases: dict, which: str, key) -> dict:
    missed = extra = 0
    for c in cases.values():
        truth, got = set(key(c["truth"])), set(key(c[which]))
        missed += len(truth - got)
        extra += len(got - truth)
    return {"missed": missed, "extra": extra}


# ---------- S08 · Cross-firm exposure ----------
def s08_graph(ctx, p: dict) -> dict:
    out = ctx.tool("sv_group_exposure", tenant=TENANT, groupHeadId=p["groupHeadId"], reportDate=p["reportDate"],
                   asOf=p["asOf"], scopes=p["scopes"])
    lines = sorted([r["reporterId"], r["counterpartyId"], r["filingRevisionId"], r["amountMinor"]] for r in out)
    history = {r["filingRevisionId"]: sorted(r["supersedes"]) for r in out if r["supersedes"]}
    return {"lines": lines, "totalMinor": sum(x[3] for x in lines), "history": dict(sorted(history.items()))}


def s08_baseline(t: dict, p: dict) -> dict:
    """The known supervisory exercise: a flat export of every submission received by asOf for the vintage, matched to
    the group's member list by exact LEI. The member list is today's register (latest assertion versions, no dates);
    revisions are not reconciled, so a corrected filing is counted next to the one it corrects. The exercise's
    distribution rules apply the persona's scopes."""
    latest: dict[str, dict] = {}
    for a in t["sv_ownership"]:
        if a["id"] not in latest or int(a["version"]) > int(latest[a["id"]]["version"]):
            latest[a["id"]] = a
    members, frontier = {p["groupHeadId"]}, [p["groupHeadId"]]
    while frontier:
        x = frontier.pop()
        for a in latest.values():
            if a["ownerId"] == x and a["verifiedControl"] == "true" and a["ownedId"] not in members:
                members.add(a["ownedId"])
                frontier.append(a["ownedId"])
    idents = _by(t["reported_identifiers"])
    lei_party = {r["fromId"]: r["toId"] for r in t["rel_identifies_reported_identifier_party"]
                 if idents[r["fromId"]]["scheme"] == "LEI" and r["toId"] in members}
    filings = _by(t["supervisory_filings"])
    reporter = {r["fromId"]: r["toId"] for r in t["rel_filed_by_supervisory_filing_party"]}
    of_exposure = {r["toId"]: r["fromId"] for r in t["rel_contains_exposure_supervisory_filing_filed_exposure"]}
    lines = []
    for e in t["filed_exposures"]:
        f = filings[of_exposure[e["id"]]]
        iid = f"{e['reportedScheme']}:{e['reportedValue']}"
        if f["reportDate"] != p["reportDate"] or _t(f["submittedAt"]) > _t(p["asOf"]) or not _visible(e, p["scopes"]):
            continue
        if e["reportedScheme"] == "LEI" and iid in lei_party:
            lines.append([reporter[f["id"]], lei_party[iid], f["id"], int(e["amountMinor"])])
    lines.sort()
    return {"lines": lines, "totalMinor": sum(x[3] for x in lines), "history": {}}


def s08_compare(cases: dict) -> dict:
    """README: 'Compare group coverage, duplicate submissions'. missed: exposure lines of the group the method does
    not count (coverage); extra: lines it counts that do not belong (superseded duplicates, non-members)."""
    key = lambda a: [tuple(x) for x in a["lines"]]
    return {"graph": _missed_extra(cases, "graph", key), "baseline": _missed_extra(cases, "baseline", key)}


# ---------- S27 · Trade reporting quality ----------
def s27_graph(ctx, p: dict) -> dict:
    out = ctx.tool("sv_trade_report_breaks", tenant=TENANT, reportDate=p["reportDate"], asOf=p["asOf"],
                   scopes=p["scopes"])
    matched, explained, impossible, unexplained = set(), {}, {}, []
    for r in out:
        cps = r["counterparts"]
        exact = [c for c in cps if c["exact"]]
        same = [c for c in cps if c["mirrored"] and c["uti"] == r["uti"]]
        life = [c for c in cps if c["mirrored"] and c["lifecycle"]]
        st = r["lastState"]
        if exact:
            matched.add(tuple(sorted([r["submissionId"], exact[0]["submissionId"]])))
        elif same:
            explained[r["submissionId"]] = {"reason": "identifier", "counterpart": same[0]["submissionId"],
                                            "chain": None}
        elif life:
            c = min(life, key=lambda x: (len(x["lifecycle"]), x["submissionId"]))
            explained[r["submissionId"]] = {"reason": "+".join(q.lower() for q in c["qualifiers"]),
                                            "counterpart": c["submissionId"], "chain": c["lifecycle"]}
        elif st and st["positionState"] in ("Closed", "Cancelled") and r["action"] not in ("TERM", "EROR"):
            impossible[r["submissionId"]] = {"action": r["action"], "state": st["positionState"],
                                             "closedState": st["closedState"], "eventId": st["eventId"]}
        else:
            unexplained.append(r["submissionId"])
    return {"matched": sorted(list(m) for m in matched), "explained": dict(sorted(explained.items())),
            "impossible": dict(sorted(impossible.items())), "unexplained": sorted(unexplained)}


def s27_baseline(t: dict, p: dict) -> dict:
    """Exact transaction-ID pairing: two reports pair only when the UTI is the same and each names the other with
    exactly the identifier the other used for itself. Everything else is an unexplained break; the method has no
    lifecycle and no identifier register. The repository's access rules apply the persona's scopes."""
    me = {r["fromId"]: r["toId"] for r in t["rel_report_submitted_by_trade_report_submission_reported_identifier"]}
    other = {r["fromId"]: r["toId"] for r in t["rel_report_names_other_trade_report_submission_reported_identifier"]}
    subs = [s for s in t["trade_report_submissions"] if s["reportDate"] == p["reportDate"]
            and _t(s["observedAt"]) <= _t(p["asOf"]) and _visible(s, p["scopes"])]
    matched, paired = set(), set()
    for s in subs:
        for o in subs:
            if o["id"] != s["id"] and o["uti"] == s["uti"] and me[o["id"]] == other[s["id"]] \
                    and other[o["id"]] == me[s["id"]]:
                matched.add(tuple(sorted([s["id"], o["id"]])))
                paired |= {s["id"], o["id"]}
    return {"matched": sorted(list(m) for m in matched), "explained": {}, "impossible": {},
            "unexplained": sorted(s["id"] for s in subs if s["id"] not in paired)}


def s27_compare(cases: dict) -> dict:
    """README: 'Compare unexplained breaks ... with exact transaction-ID pairing': reports each method leaves
    unexplained (unpaired, no novation or identifier explanation, no impossible-transition flag), over all cases."""
    return {k: sum(len(c[k]["unexplained"]) for c in cases.values()) for k in ("graph", "baseline")}


# ---------- S37 · Sanctions change impact ----------
STOP = {"ltd", "limited", "plc", "llc", "llp", "holdings", "group", "as", "ag", "sa", "bv", "the", "and"}


def s37_graph(ctx, p: dict) -> dict:
    out = ctx.tool("sv_sanctions_impact", tenant=TENANT, listVersion=p["listVersion"],
                   minConfidence=p["minConfidence"], asOf=p["asOf"], scopes=p["scopes"])
    detail = {}
    for r in out:
        detail.setdefault(r["customerId"], {
            "partyId": r["partyId"], "listingId": r["listingId"], "confidence": r["confidence"],
            "matchMethod": r["matchMethod"], "chain": r["chain"], "evidence": r["evidence"],
            "pendingCases": sorted(r["pendingCases"])})
    return {"customers": sorted(detail), "detail": dict(sorted(detail.items()))}


def s37_baseline(t: dict, p: dict) -> dict:
    """Full rescreening: every visible customer's own name against the update's listed names, alerting on a shared
    distinctive token (four letters or more, legal-form words ignored). No ownership, no screening-feed match."""
    names = {r["id"]: r["name"] for r in t["sv_parties"]}
    party = {r["fromId"]: r["toId"] for r in t["rel_customer_is_bank_customer_party"]}

    def tokens(s: str) -> set[str]:
        return {w for w in _norm(s).split() if len(w) >= 4 and w not in STOP}
    listings = [x for x in t["sanctions_listings"] if x["listVersion"] == p["listVersion"]
                and _t(x["observedAt"]) <= _t(p["asOf"])]
    detail = {}
    for c in t["bank_customers"]:
        if not _visible(c, p["scopes"]):
            continue
        for x in listings:
            hit = tokens(names[party[c["id"]]]) & tokens(x["listedName"])
            if hit:
                detail[c["id"]] = {"partyId": party[c["id"]], "listingId": x["id"], "matchedTokens": sorted(hit)}
    return {"customers": sorted(detail), "detail": dict(sorted(detail.items()))}


def s37_compare(cases: dict) -> dict:
    """README: 'Compare time to identify confirmed impacted parties and reviewer burden versus full rescreening'.
    found: truly impacted customers the method names; missed: impacted customers it does not; alerts: reviews it
    creates (reviewer burden)."""
    def score(which: str) -> dict:
        f = m = a = 0
        for c in cases.values():
            truth, got = set(c["truth"]["customers"]), set(c[which]["customers"])
            f, m, a = f + len(truth & got), m + len(truth - got), a + len(got)
        return {"found": f, "missed": m, "alerts": a}
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------- S39 · Complaint clusters ----------
def s39_graph(ctx, p: dict) -> dict:
    out = ctx.tool("sv_complaint_cluster", tenant=TENANT, complaintId=p["complaintId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    if not out:
        return {"visible": False}
    ev: dict[str, dict] = {}
    for r in out:
        e = ev.setdefault(r["complaintId"], {"via": [], "redactedText": r["redactedText"]})
        if [r["via"], r["viaName"]] not in e["via"]:
            e["via"].append([r["via"], r["viaName"]])
    for e in ev.values():
        e["via"].sort()
    return {"visible": True, "operators": sorted({r["operatorId"] for r in out}), "complaints": sorted(ev),
            "evidence": dict(sorted(ev.items()))}


def s39_baseline(t: dict, p: dict) -> dict:
    """Keyword search: the seed complaint's brand (or intermediary) name as a phrase over the complaint index (brand
    field and redacted text), received by asOf, with the index's access rules (scopes)."""
    cs = {c["id"]: c for c in t["consumer_complaints"] if _visible(c, p["scopes"])
          and _t(c["receivedAt"]) <= _t(p["asOf"])}
    if p["complaintId"] not in cs:
        return {"visible": False}
    brands = _by(t["trading_brands"])
    names = {r["id"]: r["name"] for r in t["sv_parties"]}
    brand_of = {r["fromId"]: brands[r["toId"]]["brandName"]
                for r in t["rel_about_brand_consumer_complaint_trading_brand"]}
    broker_of = {r["fromId"]: names[r["toId"]] for r in t["rel_via_broker_consumer_complaint_party"]}
    kw = brand_of.get(p["complaintId"]) or broker_of.get(p["complaintId"])
    k = kw.lower()
    hits = sorted(c for c, r in cs.items() if k in (brand_of.get(c, "") + " " + r["redactedText"]).lower())
    return {"visible": True, "keyword": kw, "complaints": hits}


def s39_compare(cases: dict) -> dict:
    """README: 'Compare validated recurring operators ... with keyword search': complaints of the seed's operator the
    method misses, and complaints it wrongly attaches, over all cases."""
    key = lambda a: a.get("complaints", [])
    return {"graph": _missed_extra(cases, "graph", key), "baseline": _missed_extra(cases, "baseline", key)}


BUNDLE = Bundle(name=B, prepare=prepare)
COMPARATORS = {
    "S08": Comparator(
        "S08", graph=s08_graph, baseline=s08_baseline, compare=s08_compare, required=[],
        note="Versioned JSON filings (revision, predecessor), register identifiers and dated control evidence (core "
             "OwnershipAssertion). The graph counts only the latest revision (history kept through SUPERSEDES), "
             "resolves a national register number to the group member and dates membership; the flat exact-LEI "
             "export double-counts a corrected filing, misses the national-ID line and uses today's members. "
             "Restricted counterparties are suppressed in both. Response hours and independent validation of "
             "simulations are not measured.",
        method={"graph": "sv_group_exposure: verified-control members (<=4 hops, dated), any-scheme identifier "
                         "resolution, latest revision by asOf, scopes",
                "baseline": "flat export of all submissions by asOf, exact LEI match to today's member list"}),
    "S27": Comparator(
        "S27", graph=s27_graph, baseline=s27_baseline, compare=s27_compare, required=["T54"],
        note="Trade reports plus CDM lifecycle events read through the T54 parser. The graph pairs counterparties "
             "through register identifiers (a BIC used for an LEI), explains a stale UTI by the CDM novation chain "
             "and flags a modification of a novated (closed) trade as an impossible transition; exact UTI+ID "
             "pairing leaves all of them as unexplained breaks. Breaks per million reports and time to correction "
             "need production volumes.",
        method={"graph": "sv_trade_report_breaks: exact, identifier-resolved and CDM-lifecycle pairing (<=3 hops, "
                         "dated), CDM state at submission",
                "baseline": "exact pairing on UTI and both counterparty identifiers as reported"}),
    "S37": Comparator(
        "S37", graph=s37_graph, baseline=s37_baseline, compare=s37_compare, required=[],
        note="Sanctions list updates with the screening feed's matches (confidence kept), dated control evidence "
             "(versioned core OwnershipAssertion) and customers with pending cases. The graph seeds only verified "
             "matches and expands through verified control, returning chain, confidence, evidence and the pending "
             "case to attach to; name rescreening misses indirect control and alerts on a namesake. Rescreening "
             "stays the required check; sending cases to the review system is not exercised.",
        method={"graph": "sv_sanctions_impact: matches >= minConfidence, verified-control expansion (<=4 hops, "
                         "dated, supersession), customers, pending cases, scopes",
                "baseline": "full rescreening of customer names against the update (shared distinctive token)"}),
    "S39": Comparator(
        "S39", graph=s39_graph, baseline=s39_baseline, compare=s39_compare, required=[],
        note="Licensed-firm register (dated trading names, appointed representatives) and complaints redacted at "
             "load. The graph clusters complaints by operator through brands and brokers valid at receipt; keyword "
             "search misses other brands and intermediaries and follows a sold brand to its new owner. Firm-size "
             "and reporting-bias normalisation and time to escalation are not measured; T22/T71 are not used.",
        method={"graph": "sv_complaint_cluster: brand and appointed-representative aliases dated at receipt, "
                         "redacted text, scopes",
                "baseline": "phrase search of the seed's brand or intermediary name over the complaint index"}),
}
