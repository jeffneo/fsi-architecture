"""Private equity and research bundle (README fixture bundle: CSV deal, director, mandate, invoice, vendor, facility plus
scoped PDFs; demonstration: "Shared supplier under different names with a restricted counsel-only path."). Run
s-research; ontology contracts/ontology/bundles/research.yaml.

Sources in seed/fixtures/bundles/research/ (CSV; every record has source, observedAt, effectiveFrom, effectiveTo and,
where it can be restricted, scope):
  parties                                          core Party: companies, suppliers, directors, partners, executives
  portfolio_companies, invoices, vendor_aliases,
  facilities, facility_operators, corporate_parents  S06: procurement extracts, alias table, supplier sites, groups
  holdings, supply_links, documents/*.txt          S09: fund holdings, published supply links with their evidence
  deals, deal_participants, identities, mandates,
  mandate_coverage, board_seats                    S21: deal rooms, identity resolution, counsel-only restricted mandates
  executives, consents (and board_seats)           S35: target executives, consent, prior boards and tenures

The "scoped PDFs" are plain-text documents with a scope header (documents/*.txt), split into core Document and Chunk
records by paragraph; no PDF is parsed. A wall-crossed source (scope mnpi) is not loaded as a Document, because the
core Document scope admits only research or fraud: its supply links carry the mnpi scope and no evidence.
Scenarios: S06, S09, S21, S35.
"""

from __future__ import annotations

import csv
import hashlib
from functools import cache
from pathlib import Path

from jobs.scenarios.harness import Bundle, Comparator, rows

TENANT = "N"
B = "research"


@cache
def _read(fixtures: Path, name: str) -> tuple[dict, ...]:
    with (fixtures / f"{name}.csv").open(newline="") as fh:
        return tuple({k: (v if v != "" else None) for k, v in r.items()} for r in csv.DictReader(fh))


def _env(run: str, r: dict, source_id: str, **extra) -> dict:
    return {"tenant": TENANT, "source": r["source"], "sourceId": source_id, "version": 1,
            "observedAt": r["observedAt"], "effectiveFrom": r["effectiveFrom"], "effectiveTo": r["effectiveTo"],
            "run": run, **extra}


def _rel(run: str, r: dict, frm: str, to: str, **extra) -> dict:
    return _env(run, r, f"{frm}>{to}@{r['effectiveFrom']}", fromId=frm, toId=to, **extra)


def documents(fixtures: Path) -> list[dict]:
    """documents/*.txt: a header (id, title, scope, published), '---', then paragraphs separated by blank lines.
    One chunk per paragraph with character offsets into the body and a content hash."""
    out = []
    for p in sorted((fixtures / "documents").glob("*.txt")):
        head, body = p.read_text().split("---\n", 1)
        meta = dict(line.split(": ", 1) for line in head.strip().splitlines())
        chunks, pos = [], 0
        for n, para in enumerate(body.rstrip("\n").split("\n\n"), start=1):
            start = body.index(para, pos)
            pos = start + len(para)
            chunks.append({"id": f"{meta['id']}#p{n}", "paragraph": n, "text": para, "offsetStart": start,
                           "offsetEnd": pos, "contentHash": hashlib.sha256(para.encode()).hexdigest()})
        out.append({**meta, "chunks": chunks})
    return out


def prepare(fixtures: Path, run: str) -> dict[str, list[dict]]:
    f = {p.stem: _read(fixtures, p.stem) for p in sorted(fixtures.glob("*.csv"))}
    t: dict[str, list[dict]] = {}

    def put(table: str, recs: list[dict]) -> None:
        t[table] = rows(B, table, recs)

    put("rs_core_party", [_env(run, r, r["id"], id=r["id"], name=r["name"], partyType=r["partyType"])
                          for r in f["parties"]])
    pfs = {r["portfolioId"]: r for r in f["portfolio_companies"]} | {r["portfolioId"]: r for r in f["holdings"]}
    put("rs_core_portfolio", [_env(run, r, p, id=p) for p, r in sorted(pfs.items())])
    put("rs_core_security", [_env(run, r, r["securityId"], id=r["securityId"]) for r in f["holdings"]])
    put("rs_core_position", [_env(run, r, r["positionId"], id=r["positionId"], marketValueMinor=r["marketValueMinor"],
                                  currency=r["currency"]) for r in f["holdings"]])
    put("rs_core_rel_security_issued_by", [_rel(run, r, r["securityId"], r["issuerId"]) for r in f["holdings"]])
    put("rs_core_rel_portfolio_has", [_rel(run, r, r["portfolioId"], r["positionId"]) for r in f["holdings"]])
    put("rs_core_rel_position_in", [_rel(run, r, r["positionId"], r["securityId"]) for r in f["holdings"]])
    put("rel_rs_corporate_parent", [_rel(run, r, r["childId"], r["parentId"], stakeBps=r["stakeBps"],
                                         controlVerified=r["controlVerified"], basis=r["basis"])
                                    for r in f["corporate_parents"]])
    # S06: one VendorRecord per (company, vendor name as invoiced), spend aggregated; alias table resolves it.
    put("rel_portfolio_company_portfolio_party", [_rel(run, r, r["portfolioId"], r["companyId"],
                                                       ownerTeam=r["ownerTeam"]) for r in f["portfolio_companies"]])
    vendors: dict[tuple, list[dict]] = {}
    for r in f["invoices"]:
        vendors.setdefault((r["companyId"], r["vendorName"]), []).append(r)
    alias = {r["vendorName"]: r for r in f["vendor_aliases"]}
    vrs, buys, res = [], [], []
    for n, ((co, name), invs) in enumerate(sorted(vendors.items()), start=1):
        first = min(invs, key=lambda r: r["invoiceDate"])
        vid = f"RS-VR-{n:03d}"
        vrs.append(_env(run, first, vid, id=vid, scope=first["scope"], vendorName=name))
        buys.append(_rel(run, first, co, vid, spendMinor=sum(int(r["amountMinor"]) for r in invs),
                         currency=first["currency"]))
        if name in alias:  # an unknown vendor name stays unresolved
            res.append(_rel(run, {**alias[name], "effectiveFrom": first["effectiveFrom"]}, vid, alias[name]["partyId"],
                            method=alias[name]["method"]))
    put("vendor_records", vrs)
    put("rel_buys_from_vendor_party_vendor_record", buys)
    put("rel_vendor_resolves_to_vendor_record_party", res)
    put("supplier_sites", [_env(run, r, r["id"], id=r["id"], scope=r["scope"], name=r["name"], country=r["country"])
                           for r in f["facilities"]])
    put("rel_operates_supplier_site_party_supplier_site", [_rel(run, r, r["companyId"], r["siteId"])
                                                           for r in f["facility_operators"]])
    # S09: documents → Document + Chunk; supply links with evidence
    docs = documents(fixtures)
    src = {"source": "research-library", "observedAt": "2026-06-05T00:00:00Z", "effectiveTo": None}
    put("rs_core_document", [_env(run, {**src, "effectiveFrom": f"{d['published']}T00:00:00Z"}, d["id"], id=d["id"],
                                  scope=d["scope"], published=d["published"]) for d in docs])
    put("rs_core_chunk", [_env(run, {**src, "effectiveFrom": f"{d['published']}T00:00:00Z"}, c["id"], id=c["id"],
                               page=1, text=c["text"], paragraph=c["paragraph"], published=d["published"],
                               offsetStart=c["offsetStart"], offsetEnd=c["offsetEnd"], contentHash=c["contentHash"],
                               scope=d["scope"]) for d in docs for c in d["chunks"]])
    put("rs_core_rel_chunk_part_of", [_rel(run, {**src, "effectiveFrom": f"{d['published']}T00:00:00Z"}, c["id"],
                                           d["id"]) for d in docs for c in d["chunks"]])
    links = f["supply_links"]
    put("supply_relations", [_env(run, r, r["id"], id=r["id"], scope=r["scope"], published=r["published"],
                                  product=r["product"]) for r in links])
    put("rel_supply_buyer_supply_relation_party", [_rel(run, r, r["id"], r["buyerId"]) for r in links])
    put("rel_supply_seller_supply_relation_party", [_rel(run, r, r["id"], r["sellerId"]) for r in links])
    put("rel_supply_evidence_supply_relation_chunk", [_rel(run, r, r["id"], f"{r['docId']}#p{r['paragraph']}")
                                                      for r in links if r["docId"]])
    # S21
    put("private_deals", [_env(run, r, r["id"], id=r["id"], scope=r["scope"], name=r["name"]) for r in f["deals"]])
    put("rel_deal_participant_private_deal_party", [_rel(run, r, r["dealId"], r["partyId"], role=r["role"])
                                                    for r in f["deal_participants"]])
    put("rel_same_identity_party_party", [_rel(run, r, r["fromId"], r["toId"], verified=r["verified"],
                                               method=r["method"]) for r in f["identities"]])
    put("restricted_mandates", [_env(run, r, r["id"], id=r["id"], scope=r["scope"], name=r["name"],
                                     restrictionType=r["restrictionType"], memoRef=r["memoRef"])
                                for r in f["mandates"]])
    put("rel_mandate_restricts_restricted_mandate_party", [_rel(run, r, r["mandateId"], r["partyId"])
                                                           for r in f["mandate_coverage"]])
    seats = f["board_seats"]
    put("board_seats", [_env(run, r, r["id"], id=r["id"], scope=r["scope"], role=r["role"], startDate=r["startDate"],
                             endDate=r["endDate"], nominatedByFirm=r["nominatedByFirm"]) for r in seats])
    put("rel_holds_seat_party_board_seat", [_rel(run, r, r["holderId"], r["id"]) for r in seats])
    put("rel_seat_at_board_seat_party", [_rel(run, r, r["id"], r["companyId"]) for r in seats])
    # S35
    put("rel_executive_of_party_party", [_rel(run, r, r["personId"], r["companyId"], title=r["title"])
                                         for r in f["executives"]])
    put("contact_consents", [_env(run, r, r["id"], id=r["id"], status=r["status"]) for r in f["consents"]])
    put("rel_gave_contact_consent_party_contact_consent", [_rel(run, r, r["personId"], r["id"])
                                                           for r in f["consents"]])
    return t


# ---------- helpers for baselines ----------
def _visible(r: dict, scopes: list[str]) -> bool:
    return not r.get("scope") or r["scope"] in scopes


def _names(t: dict) -> dict[str, str]:
    return {r["id"]: r["name"] for r in t["rs_core_party"]}


def _fold(s: str) -> str:
    return " ".join(s.casefold().split())


# ---------- S06 · Portfolio supplier overlap ----------
def s06_graph(ctx, p: dict) -> dict:
    r = ctx.tool("rs_site_supplier_overlap", tenant=TENANT, siteId=p["siteId"], asOf=p["asOf"], scopes=p["scopes"])[0]
    return {"affectedCompanies": r["affectedCompanies"], "owners": sorted(r["owners"]),
            "ultimateParents": sorted(r["parents"]) if r["affectedCompanies"] else []}


def s06_baseline(t: dict, p: dict) -> dict:
    """Vendor-name matching across the procurement extracts the persona may see: invoice vendor names equal
    (case-insensitively) to the legal name of a company the supplier master lists at the site. No alias table, no
    group structure, no dates."""
    names = _names(t)
    operators = {_fold(names[r["fromId"]]) for r in t["rel_operates_supplier_site_party_supplier_site"]
                 if r["toId"] == p["siteId"]}
    vr = {r["id"]: r for r in t["vendor_records"] if _visible(r, p["scopes"]) and _fold(r["vendorName"]) in operators}
    cos = {r["fromId"] for r in t["rel_buys_from_vendor_party_vendor_record"] if r["toId"] in vr}
    owners = {r["ownerTeam"] for r in t["rel_portfolio_company_portfolio_party"] if r["toId"] in cos}
    return {"affectedCompanies": len(cos), "owners": sorted(owners), "ultimateParents": []}


def s06_compare(cases: dict) -> dict:
    """README: spend newly attributed to common parents is masked here (deal teams see counts and owners only), so the
    comparison counts affected portfolio companies the method misses (or over-counts)."""
    def score(which):
        return {"companiesMissed": sum(max(0, c["truth"]["affectedCompanies"] - c[which]["affectedCompanies"])
                                       for c in cases.values()),
                "companiesOvercounted": sum(max(0, c[which]["affectedCompanies"] - c["truth"]["affectedCompanies"])
                                            for c in cases.values())}
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------- S09 · Event-driven research ----------
def s09_graph(ctx, p: dict) -> dict:
    out = ctx.tool("rs_event_exposure", tenant=TENANT, portfolioId=p["portfolioId"], siteId=p["siteId"],
                   asOf=p["asOf"], scopes=p["scopes"])
    return {"impacted": [{"securityId": r["securityId"], "hops": r["hops"],
                          "evidence": [c for per_link in r["evidence"] for c in per_link]} for r in out]}


def s09_baseline(t: dict, p: dict) -> dict:
    """Ticker/name search: the news names the site's operator; the analyst searches the portfolio for holdings whose
    issuer name contains the operator's first name token. No supply-chain links, no evidence."""
    names = _names(t)
    ops = [names[r["fromId"]] for r in t["rel_operates_supplier_site_party_supplier_site"] if r["toId"] == p["siteId"]]
    tokens = {o.split()[0].casefold() for o in ops}
    held = {r["toId"] for r in t["rs_core_rel_portfolio_has"] if r["fromId"] == p["portfolioId"]}
    sec = {r["fromId"]: r["toId"] for r in t["rs_core_rel_position_in"] if r["fromId"] in held}
    issuer = {r["fromId"]: r["toId"] for r in t["rs_core_rel_security_issued_by"]}
    hits = sorted({s for s in sec.values() if any(tok in names[issuer[s]].casefold() for tok in tokens)})
    return {"impacted": [{"securityId": s, "hops": 0, "evidence": []} for s in hits]}


def s09_compare(cases: dict) -> dict:
    """README: 'relevant names in top 20' (every list here is shorter than 20): relevant holdings missed and
    irrelevant names returned. Lead time is not simulated."""
    def ids(r):
        return {x["securityId"] for x in r["impacted"]}

    def score(which):
        return {"relevantMissed": sum(len(ids(c["truth"]) - ids(c[which])) for c in cases.values()),
                "irrelevantNames": sum(len(ids(c[which]) - ids(c["truth"])) for c in cases.values())}
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------- S21 · Deal conflict checks ----------
def review_token(deal_id: str, as_of: str) -> str:
    """The deal team's receipt: derived from the request only, so it is the same shape and says the same thing
    whether or not a conflict exists."""
    return "rt-" + hashlib.sha256(f"{deal_id}|{as_of}".encode()).hexdigest()[:16]


def _conflicts(rows_: list[dict]) -> list[dict]:
    seen: dict[tuple, dict] = {}
    for r in rows_:  # rows are ordered by participant, mandate, path length: keep the shortest explanation
        seen.setdefault((r["participantId"], r["mandateId"]), {"participantId": r["participantId"],
                                                               "mandateId": r["mandateId"], "via": r["via"]})
    return [seen[k] for k in sorted(seen)]


def s21_graph(ctx, p: dict) -> dict:
    if p["persona"] == "counsel":
        return {"conflicts": _conflicts(ctx.tool("rs_conflict_evidence", tenant=TENANT, dealId=p["dealId"],
                                                 asOf=p["asOf"], scopes=p["scopes"]))}
    # The segregated conflicts service runs with counsel's scope plus the deal room's, files the evidence for counsel
    # and returns only a review token to the deal team. The team's own scopes cannot read the evidence.
    ctx.tool("rs_conflict_evidence", tenant=TENANT, dealId=p["dealId"], asOf=p["asOf"],
             scopes=sorted({*p["scopes"], "counsel"}))
    own = ctx.tool("rs_conflict_evidence", tenant=TENANT, dealId=p["dealId"], asOf=p["asOf"], scopes=p["scopes"])
    return {"reviewToken": review_token(p["dealId"], p["asOf"]), "status": "submitted",
            "evidenceVisibleToTeam": bool(own)}


def s21_baseline(t: dict, p: dict) -> dict:
    """List screening: participants' names matched (case-insensitively) against the names of parties on the restricted
    list, whatever its dates. The screening tool returns its hits to whoever runs it: it has no information barrier."""
    names = _names(t)
    listed: dict[str, str] = {}
    for r in t["rel_mandate_restricts_restricted_mandate_party"]:
        listed.setdefault(_fold(names[r["toId"]]), r["fromId"])
    hits = [{"participantId": r["toId"], "mandateId": listed[_fold(names[r["toId"]])], "via": [r["toId"]]}
            for r in t["rel_deal_participant_private_deal_party"]
            if r["fromId"] == p["dealId"] and _fold(names[r["toId"]]) in listed]
    return {"conflicts": sorted(hits, key=lambda x: (x["participantId"], x["mandateId"]))}


def s21_compare(cases: dict) -> dict:
    """README: 'Compare missed known conflicts ... Negative-test disclosure to unauthorized teams.' Counsel cases count
    missed and spurious conflicts; the deal-team case counts any participant or mandate the team is shown."""
    def pairs(r):
        return {(x["participantId"], x["mandateId"]) for x in r.get("conflicts", [])}

    def score(which):
        s = {"missedConflicts": 0, "spuriousConflicts": 0, "disclosures": 0}
        for c in cases.values():
            if c["params"]["persona"] == "counsel":
                s["missedConflicts"] += len(pairs(c["truth"]) - pairs(c[which]))
                s["spuriousConflicts"] += len(pairs(c[which]) - pairs(c["truth"]))
            else:
                s["disclosures"] += len(pairs(c[which])) + int(bool(c[which].get("evidenceVisibleToTeam")))
        return s
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------- S35 · Deal sourcing ----------
def s35_graph(ctx, p: dict) -> dict:
    out = ctx.tool("rs_introduction_paths", tenant=TENANT, targetId=p["targetId"], asOf=p["asOf"], scopes=p["scopes"])
    return {"introductions": [{"executiveId": r["executiveId"], "partnerId": r["partnerId"],
                               "viaCompanyId": r["viaCompanyId"], "overlapDays": r["overlapDays"]} for r in out]}


def s35_baseline(t: dict, p: dict) -> dict:
    """A flat CRM export of board memberships: any target executive who ever sat on a board where a firm-nominated
    partner also sat, with no tenure overlap, consent or date check; seats outside the persona's scopes are hidden."""
    seat = {r["id"]: r for r in t["board_seats"] if _visible(r, p["scopes"])}
    holder = {r["toId"]: r["fromId"] for r in t["rel_holds_seat_party_board_seat"] if r["toId"] in seat}
    company = {r["fromId"]: r["toId"] for r in t["rel_seat_at_board_seat_party"] if r["fromId"] in seat}
    execs = {r["fromId"] for r in t["rel_executive_of_party_party"] if r["toId"] == p["targetId"]}
    out = set()
    for s_e, person in holder.items():
        if person not in execs:
            continue
        for s_p, partner in holder.items():
            if s_p != s_e and partner != person and seat[s_p]["nominatedByFirm"] == "true" \
                    and company[s_p] == company[s_e]:
                out.add((person, partner, company[s_e]))
    return {"introductions": [{"executiveId": e, "partnerId": pt, "viaCompanyId": co, "overlapDays": None}
                              for e, pt, co in sorted(out)]}


def s35_compare(cases: dict) -> dict:
    """Introductions proposed that are not credible (no 90-day tenure overlap), not authorized (no consent) or not in
    force, and credible ones missed. Meetings per target need a matched-cohort field test."""
    def trip(r):
        return {(x["executiveId"], x["partnerId"], x["viaCompanyId"]) for x in r["introductions"]}

    def score(which):
        return {"notCredibleOrUnauthorized": sum(len(trip(c[which]) - trip(c["truth"])) for c in cases.values()),
                "credibleMissed": sum(len(trip(c["truth"]) - trip(c[which])) for c in cases.values())}
    return {"graph": score("graph"), "baseline": score("baseline")}


BUNDLE = Bundle(name=B, prepare=prepare)
COMPARATORS = {
    "S06": Comparator(
        "S06", graph=s06_graph, baseline=s06_baseline, compare=s06_compare, required=[],
        note="CSV procurement extracts, vendor alias table, supplier sites and group links. The graph resolves three "
             "vendor names to two Corvane companies at one site and returns only masked counts, owner teams and the "
             "ultimate parent; vendor-name matching finds one company. A portfolio company under an information "
             "barrier is not counted. Validated precision on real outages and contact time are not simulated.",
        method={"graph": "rs_site_supplier_overlap: portfolio company → vendor record → resolved supplier → site, "
                         "parents ≤3 hops, dated and scoped; masked output",
                "baseline": "vendor-name matching of procurement extracts to the site operators' legal names"}),
    "S09": Comparator(
        "S09", graph=s09_graph, baseline=s09_baseline, compare=s09_compare, required=[],
        note="CSV holdings and supply links; text documents with a scope header stand in for licensed PDFs (no PDF "
             "is parsed). Links published after the event, and a wall-crossed (mnpi) link, never count; each "
             "impacted holding cites its chunks. Name search finds the operator's own bond and a name-alike. Lead "
             "time and notebook delivery (T33, T61) are not simulated.",
        method={"graph": "rs_event_exposure: holding → issuer → ≤2 published supply links → site operator, "
                         "published before the event, with cited chunks",
                "baseline": "ticker/name search of the holdings for the operator's name"}),
    "S21": Comparator(
        "S21", graph=s21_graph, baseline=s21_baseline, compare=s21_compare, required=[],
        note="CSV deals, participants, identity links, board seats and counsel-only mandates. Counsel sees conflicts "
             "through verified identities and current board seats; the deal team gets a review token whose shape "
             "does not depend on the result, and cannot read the evidence. List screening misses the indirect "
             "director conflict and shows its hit to the deal team. Keycloak/OPA enforcement (T43, T44) is not run.",
        method={"graph": "rs_conflict_evidence under counsel scope (direct, current seat, verified identity); "
                         "deal team receives a token only",
                "baseline": "name list screening, results returned to the requester (no information barrier)"}),
    "S35": Comparator(
        "S35", graph=s35_graph, baseline=s35_baseline, compare=s35_compare, required=[],
        note="CSV board seats with tenures, executives and consent records. Only executives with consent and at least "
             "90 days of overlapping tenure with a firm-nominated partner are proposed; a confidential fund's seats "
             "stay hidden. A flat co-board export proposes stale and withdrawn contacts. Meeting rates need a "
             "matched-cohort field test.",
        method={"graph": "rs_introduction_paths: partner → prior board ← executive → target, tenure overlap ≥90 "
                         "days, consent in force, scoped",
                "baseline": "flat CRM co-board export, no tenure, consent or date check"}),
}
