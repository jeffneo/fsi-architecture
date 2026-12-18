"""Lending and private credit bundle (README fixture bundle: CSV facility, borrower, guarantor, pledgedAsset, lienRank,
amountMinor). Run s-lending; ontology contracts/ontology/bundles/lending.yaml.

Sources in seed/fixtures/bundles/lending/:
  fineract_extract.json     the bank's core lending system: Fineract API responses, read by the T62 adapter's own
                            parser and projection (clients, loans, guarantors, groups)
  kyc_parties.csv           KYC entities that are not Fineract clients (parents, sponsors, mortgage parties)
  kyc_links.csv             KYC ownership, control and economic dependence, with verification and dates
  group_hierarchy.csv       the credit department's existing group hierarchy (the S13 incumbent)
  servicing_extract.csv     private credit servicers' extracts: facility, borrower, guarantor, pledgedAsset, lienRank,
                            amountMinor, with each servicer's own asset reference and address
  mortgage_applications.csv residential mortgage applications with appraiser, broker, buyer and property

Scenarios: S13 (commercial credit groups), S14 (mortgage misrepresentation), S22 (covenant and collateral overlap).
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

from adapters.T62_fineract.contract import parse as fineract_parse
from adapters.T62_fineract.contract import project as fineract_project
from jobs.scenarios.harness import Bundle, Comparator, rows

B = "lending"
TENANT = "N"
OBSERVED = "2026-06-30T06:00:00Z"
PRODUCT_SCOPE = {"Workout Restructure": "workout"}  # Fineract loan products the workout unit alone may see
LABEL_TABLE = {"Party": "ln_parties", "LoanFacility": "loan_facilitys", "CreditGuarantee": "credit_guarantees",
               "LendingGroup": "lending_groups"}
REL_TABLE = {"BORROWS_UNDER": "rel_borrows_under_party_loan_facility",
             "PROVIDES_CREDIT_GUARANTEE": "rel_provides_credit_guarantee_party_credit_guarantee",
             "CREDIT_GUARANTEE_FOR": "rel_credit_guarantee_for_credit_guarantee_loan_facility",
             "MEMBER_OF_LENDING_GROUP": "rel_member_of_lending_group_party_lending_group"}


def _ts(day: str | None) -> str | None:
    return f"{day}T00:00:00Z" if day else None


def _env(run: str, source: str, source_id: str, start: str, end: str | None = None, **extra) -> dict:
    return {"tenant": TENANT, "source": source, "sourceId": source_id, "version": 1, "observedAt": OBSERVED,
            "effectiveFrom": _ts(start), "effectiveTo": _ts(end), "run": run, **extra}


def _csv(path: Path) -> list[dict]:
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def prepare(fixtures: Path, run: str) -> dict[str, list[dict]]:
    t: dict[str, list[dict]] = {}
    recs: dict[str, list[dict]] = {}

    def add(table: str, rec: dict) -> None:
        recs.setdefault(table, []).append(rec)

    # Core lending system through T62: the adapter's own parser and projection, re-enveloped for this run.
    raw = (fixtures / "fineract_extract.json").read_bytes()
    parsed, meta = fineract_parse(raw)
    if meta["rejected"]:
        raise ValueError(f"fineract extract: rejected records {meta['rejected']}")
    eff = fineract_project(parsed, meta["extractedAt"])
    parties = set()
    for n in eff.nodes:
        rec = {**n["key"], **n["props"], "run": run}
        if n["label"] == "LoanFacility":
            rec["scope"] = PRODUCT_SCOPE.get(rec.get("product"))
        if n["label"] == "Party":
            parties.add(rec["id"])
        add(LABEL_TABLE[n["label"]], rec)
    for r in eff.rels:
        add(REL_TABLE[r["type"]], {**r["key"], **r["props"], "run": run, "fromId": r["from"]["key"]["id"],
                                   "toId": r["to"]["key"]["id"]})
    for p in _csv(fixtures / "kyc_parties.csv"):
        if p["id"] not in parties:
            add("ln_parties", _env(run, "kyc", p["id"], p["effectiveFrom"], id=p["id"], name=p["name"],
                                   partyType=p["partyType"]))
    rel_of = {"ownership": "rel_credit_owns_stake_party_party", "control": "rel_credit_controls_party_party",
              "economic_dependence": "rel_credit_depends_on_party_party"}
    for i, k in enumerate(_csv(fixtures / "kyc_links.csv"), 1):
        e = _env(run, "kyc", f"LN-KYC-{i}:{k['fromParty']}>{k['toParty']}", k["effectiveFrom"], k["effectiveTo"],
                 fromId=k["fromParty"], toId=k["toParty"], verified=k["verified"], documentId=k["documentId"])
        if k["basis"] == "ownership":
            e["stakeBps"] = k["stakeBps"]
        elif k["basis"] == "control":
            e["basis"] = "management or voting agreement"
        else:
            e["revenueShareBps"] = k["stakeBps"]
        add(rel_of[k["basis"]], e)
    # The incumbent group hierarchy, kept as LendingGroup(groupType credit-hierarchy): only the S13 baseline reads it.
    seen = set()
    for h in _csv(fixtures / "group_hierarchy.csv"):
        if h["groupId"] not in seen:
            seen.add(h["groupId"])
            add("lending_groups", _env(run, "credit-hierarchy", h["groupId"], "2025-01-01", id=h["groupId"],
                                       name=h["groupName"], groupType="credit-hierarchy"))
        add("rel_member_of_lending_group_party_lending_group",
            _env(run, "credit-hierarchy", f"{h['groupId']}:{h['member']}", "2025-01-01", fromId=h["member"],
                 toId=h["groupId"]))
    # Private credit servicing extracts.
    for s in _csv(fixtures / "servicing_extract.csv"):
        scope = s["scope"] or None
        src = f"servicer:{s['servicer']}"
        if s["lineType"] == "facility":
            add("loan_facilitys", _env(run, src, s["lineId"], s["effectiveFrom"], s["effectiveTo"] or None,
                                       id=s["facility"], lender="private-credit", servicer=s["servicer"],
                                       limitMinor=s["amountMinor"], drawnMinor=s["drawnMinor"],
                                       currency=s["currency"], status="Active", scope=scope))
            add("rel_borrows_under_party_loan_facility",
                _env(run, src, f"{s['lineId']}:borrower", s["effectiveFrom"], s["effectiveTo"] or None,
                     fromId=s["borrower"], toId=s["facility"], role="borrower"))
        elif s["lineType"] == "guarantee":
            gid = f"{s['facility']}/G/{s['guarantor']}"
            add("credit_guarantees", _env(run, src, s["lineId"], s["effectiveFrom"], s["effectiveTo"] or None,
                                          id=gid, guarantorType="SPONSOR", amountMinor=s["amountMinor"],
                                          documentId=s["documentId"], scope=scope))
            add("rel_provides_credit_guarantee_party_credit_guarantee",
                _env(run, src, f"{s['lineId']}:by", s["effectiveFrom"], s["effectiveTo"] or None,
                     fromId=s["guarantor"], toId=gid))
            add("rel_credit_guarantee_for_credit_guarantee_loan_facility",
                _env(run, src, f"{s['lineId']}:for", s["effectiveFrom"], s["effectiveTo"] or None, fromId=gid,
                     toId=s["facility"]))
        elif s["lineType"] == "pledge":
            pid = f"LN-PL-{s['lineId']}"
            verified = s["assetVerified"] == "true" and s["assetRegistryId"]
            aid = s["assetRegistryId"] if verified else f"LN-AS-{s['lineId']}"
            add("collateral_pledges", _env(run, src, s["lineId"], s["effectiveFrom"], s["effectiveTo"] or None,
                                           id=pid, lienRank=s["lienRank"], amountMinor=s["amountMinor"],
                                           servicerAssetRef=s["pledgedAsset"], recordedAddress=s["assetAddress"],
                                           documentId=s["documentId"], scope=scope))
            add("pledged_assets", _env(run, "asset-registry" if verified else src, aid, "2024-01-01", id=aid,
                                       registryId=s["assetRegistryId"] or None, address=s["assetAddress"],
                                       verified="true" if verified else "false"))
            add("rel_pledge_secures_collateral_pledge_loan_facility",
                _env(run, src, f"{s['lineId']}:secures", s["effectiveFrom"], s["effectiveTo"] or None, fromId=pid,
                     toId=s["facility"]))
            add("rel_pledge_of_asset_collateral_pledge_pledged_asset",
                _env(run, src, f"{s['lineId']}:asset", s["effectiveFrom"], s["effectiveTo"] or None, fromId=pid,
                     toId=aid))
    # One PledgedAsset per verified registry id, whichever servicer recorded it first (its address is kept as the
    # asset's; each servicer's own address stays on its pledge).
    uniq: dict[str, dict] = {}
    for a in recs.get("pledged_assets", []):
        uniq.setdefault(a["id"], a)
    recs["pledged_assets"] = list(uniq.values())
    # Mortgage applications.
    props = {}
    for m in _csv(fixtures / "mortgage_applications.csv"):
        src, day = "mortgage-origination", m["submittedAt"]
        add("mortgage_applications", _env(run, src, m["applicationId"], day, id=m["applicationId"],
                                          lender=m["lender"], branch=m["branch"], market=m["market"],
                                          appraisedMinor=m["appraisedMinor"], priceMinor=m["priceMinor"],
                                          currency=m["currency"], scope=m["scope"] or None))
        props.setdefault(m["propertyId"], _env(run, "land-registry", m["propertyId"], "2024-01-01",
                                               id=m["propertyId"], market=m["market"], address=m["propertyAddress"]))
        for rtype, col in (("appraised_by", "appraiser"), ("brokered_by", "broker"), ("applicant", "buyer")):
            add(f"rel_mortgage_{rtype}_mortgage_application_party",
                _env(run, src, f"{m['applicationId']}:{col}", day, fromId=m["applicationId"], toId=m[col]))
        add("rel_mortgage_on_property_mortgage_application_mortgage_property",
            _env(run, src, f"{m['applicationId']}:property", day, fromId=m["applicationId"], toId=m["propertyId"]))
    recs["mortgage_propertys"] = list(props.values())
    for table, rs in recs.items():
        t[table] = rows(B, table, rs)
    return t


# ---------------------------------------------------------------- helpers for the baselines (the incumbents)
def _visible(r: dict, scopes: list[str]) -> bool:
    return r.get("scope", "") in ("", *scopes)


def _index(rows_: list[dict], key: str = "id") -> dict:
    return {r[key]: r for r in rows_}


# ---------------------------------------------------------------- S13 · Commercial credit groups
def s13_graph(ctx, p: dict) -> dict:
    out = ctx.tool("lending_credit_group", tenant=TENANT, facilityId=p["facilityId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    if not out:
        return {"visible": False}
    r = out[0]
    return {"visible": True, "borrower": r["borrower"], "group": sorted(r["members"]),
            "links": sorted(r["links"]), "dependents": sorted(r["dependents"]),
            "facilities": sorted(r["facilities"]), "limitMinor": r["limitMinor"], "drawnMinor": r["drawnMinor"],
            "guaranteedLimitMinor": r["guaranteedLimitMinor"]}


def s13_baseline(t: dict, p: dict) -> dict:
    """The existing group hierarchy: the borrower's hierarchy group as maintained today (majority ownership only),
    and the facilities of its members from the loan extract. No control, guarantees or dependence; no history. The
    core system's product permissions (scopes) apply."""
    fac = _index(t["loan_facilitys"])
    f = fac.get(p["facilityId"])
    if f is None or not _visible(f, p["scopes"]):
        return {"visible": False}
    borrower_of = {r["toId"]: r["fromId"] for r in t["rel_borrows_under_party_loan_facility"]}
    hier = {g["id"] for g in t["lending_groups"] if g["groupType"] == "credit-hierarchy"}
    member = [(r["fromId"], r["toId"]) for r in t["rel_member_of_lending_group_party_lending_group"]
              if r["toId"] in hier]
    b = borrower_of[f["id"]]
    gid = next((g for m, g in member if m == b), None)
    group = sorted({m for m, g in member if g == gid}) if gid else [b]
    facs = sorted(x["id"] for x in t["loan_facilitys"] if borrower_of.get(x["id"]) in group
                  and _visible(x, p["scopes"]))
    return {"visible": True, "borrower": b, "group": group, "links": [], "dependents": [], "facilities": facs,
            "limitMinor": sum(int(fac[x]["limitMinor"]) for x in facs),
            "drawnMinor": sum(int(fac[x]["drawnMinor"]) for x in facs), "guaranteedLimitMinor": 0}


def s13_compare(cases: dict) -> dict:
    """README: 'Compare verified exceptions found ... against the existing group hierarchy.' Per method: group members
    the truth has that the method missed (limits that would accumulate unseen) and parties wrongly grouped."""
    def score(which: str) -> dict:
        missed = wrong = 0
        for c in cases.values():
            truth, got = set(c["truth"].get("group", [])), set(c[which].get("group", []))
            missed += len(truth - got)
            wrong += len(got - truth)
        return {"missedMembers": missed, "wronglyGrouped": wrong}
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------------------------------------------------------------- S14 · Mortgage misrepresentation
PAIR_MIN, LENDERS_MIN, SHARE_MIN_BPS = 3, 2, 5000


def s14_graph(ctx, p: dict) -> dict:
    out = ctx.tool("lending_mortgage_pattern", tenant=TENANT, applicationId=p["applicationId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    if not out:
        return {"visible": False}
    r = out[0]
    apps = sorted(x["id"] for x in r["pair"])
    lenders = len({x["lender"] for x in r["pair"]})
    share = len(apps) * 10000 // r["appraiserMarketVolume"]
    return {"visible": True, "appraiser": r["appraiser"], "broker": r["broker"], "market": r["market"],
            "applications": apps, "lenders": lenders, "appraiserMarketVolume": r["appraiserMarketVolume"],
            "shareBps": share,
            "flagged": len(apps) >= PAIR_MIN and lenders >= LENDERS_MIN and share >= SHARE_MIN_BPS}


def s14_baseline(t: dict, p: dict) -> dict:
    """File-level checks: each application on its own fields. Referred when the appraisal exceeds the price by more
    than 10%. Scopes apply (staff mortgages are restricted)."""
    a = _index(t["mortgage_applications"]).get(p["applicationId"])
    if a is None or not _visible(a, p["scopes"]):
        return {"visible": False}
    over = int(a["appraisedMinor"]) * 100 > int(a["priceMinor"]) * 110
    return {"visible": True, "flagged": over, "reason": "appraisal > 110% of price" if over else None}


def s14_compare(cases: dict) -> dict:
    """README: 'Compare confirmed defects per sample at fixed review budget against file-level checks.' One referral
    per case: confirmed defects referred (truth flagged, method flagged) and false referrals."""
    def score(which: str) -> dict:
        hit = sum(1 for c in cases.values() if c["truth"].get("flagged") and c[which].get("flagged"))
        false = sum(1 for c in cases.values() if not c["truth"].get("flagged") and c[which].get("flagged"))
        return {"confirmedDefectsReferred": hit, "falseReferrals": false}
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------------------------------------------------------------- S22 · Covenant and collateral overlap
def s22_graph(ctx, p: dict) -> dict:
    out = ctx.tool("lending_collateral_overlap", tenant=TENANT, facilityId=p["facilityId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    if not out:
        return {"visible": False}
    r = out[0]
    key = lambda x: sorted(x.items())
    return {"visible": True, "sharedAssets": sorted(r["sharedAssets"], key=key),
            "sharedSponsors": sorted(r["sharedSponsors"], key=key)}


_ABBR = {"rd": "road", "st": "street", "est": "estate", "ave": "avenue"}


def _addr_key(a: str) -> str:
    toks = re.sub(r"[^a-z0-9 ]", " ", a.lower()).split()
    out, skip = [], False
    for tok in toks:
        if skip:
            skip = False
            continue
        if tok == "unit":
            skip = True
            continue
        out.append(_ABBR.get(tok, tok))
    return " ".join(out)


def s22_baseline(t: dict, p: dict) -> dict:
    """Spreadsheet reconciliation of the servicing extracts: pledges matched on the recorded street address (case,
    punctuation and unit number dropped, common abbreviations expanded); sponsors on the guarantor column. No
    registry identifiers, no effective dates; the workout scope applies."""
    fac = _index(t["loan_facilitys"])
    f = fac.get(p["facilityId"])
    if f is None or not _visible(f, p["scopes"]):
        return {"visible": False}
    borrower_of = {r["toId"]: r["fromId"] for r in t["rel_borrows_under_party_loan_facility"]}
    pledge_fac = {r["fromId"]: r["toId"] for r in t["rel_pledge_secures_collateral_pledge_loan_facility"]}
    pledges = [x for x in t["collateral_pledges"] if _visible(x, p["scopes"])
               and _visible(fac[pledge_fac[x["id"]]], p["scopes"])]
    mine = [x for x in pledges if pledge_fac[x["id"]] == f["id"]]
    shared = []
    for m in mine:
        for o in pledges:
            g = pledge_fac[o["id"]]
            if g != f["id"] and _addr_key(o["recordedAddress"]) == _addr_key(m["recordedAddress"]):
                shared.append({"asset": _addr_key(m["recordedAddress"]), "facility": g, "borrower": borrower_of[g],
                               "lienRank": int(o["lienRank"]), "ownLienRank": int(m["lienRank"])})
    guar = {r["toId"]: r["fromId"] for r in t["rel_provides_credit_guarantee_party_credit_guarantee"]}
    gfac = {r["fromId"]: r["toId"] for r in t["rel_credit_guarantee_for_credit_guarantee_loan_facility"]}
    gs = [(guar[g["id"]], gfac[g["id"]]) for g in t["credit_guarantees"] if _visible(g, p["scopes"])
          and g["id"] in gfac and _visible(fac[gfac[g["id"]]], p["scopes"])]
    sponsors = {s for s, x in gs if x == f["id"]}
    ss = [{"sponsor": s, "facility": x, "borrower": borrower_of[x]} for s, x in gs if s in sponsors and x != f["id"]]
    key = lambda x: sorted(x.items())
    return {"visible": True, "sharedAssets": sorted(shared, key=key), "sharedSponsors": sorted(ss, key=key)}


def s22_compare(cases: dict) -> dict:
    """README: 'Measure verified duplicate pledges, false matches ... versus spreadsheet reconciliation.' A duplicate
    pledge is (the case's facility, another facility) holding the same verified asset in force."""
    def score(which: str) -> dict:
        found = false = 0
        for c in cases.values():
            truth = {x["facility"] for x in c["truth"].get("sharedAssets", [])}
            got = {x["facility"] for x in c[which].get("sharedAssets", [])}
            found += len(truth & got)
            false += len(got - truth)
        return {"verifiedDuplicates": found, "falseMatches": false}
    return {"graph": score("graph"), "baseline": score("baseline")}


BUNDLE = Bundle(name=B, prepare=prepare)
COMPARATORS = {
    "S13": Comparator(
        "S13", graph=s13_graph, baseline=s13_baseline, compare=s13_compare, required=["T62"],
        note="Fineract loan extract read through T62 plus KYC links and the existing group hierarchy. The graph "
             "groups by verified majority ownership, verified control and guarantees (not Fineract group "
             "membership, not unverified claims), lists economic dependants separately and reports guaranteed "
             "limits apart from drawn amounts. The hierarchy misses a controlled and a guaranteed borrower and "
             "includes an acquisition that completes after the as-of date. Credit-officer confirmation before "
             "aggregation (README approach) is not simulated.",
        method={"graph": "lending_credit_group: ownership > 50% verified, verified control and guarantees up to 10 "
                         "hops, dated and scoped; dependants and guaranteed limits reported separately",
                "baseline": "existing group hierarchy (majority ownership, current state) plus the loan extract"}),
    "S14": Comparator(
        "S14", graph=s14_graph, baseline=s14_baseline, compare=s14_compare, required=[],
        note="Mortgage application CSV. The graph refers an appraiser-broker pair that recurs across lenders and "
             "dominates the appraiser's volume in its local market; a high-volume legitimate appraiser's repeated "
             "broker stays below the share threshold. File-level checks refer only the over-valued file. Regional "
             "bias is addressed only by normalizing within one market (a single-market fixture cannot test it); "
             "document attributes and OpenSearch are not used.",
        method={"graph": "lending_mortgage_pattern: same appraiser and broker, >= 3 applications, >= 2 lenders, >= "
                         "50% of the appraiser's in-market volume, dated and scoped",
                "baseline": "file-level check: appraisal more than 10% over price"}),
    "S22": Comparator(
        "S22", graph=s22_graph, baseline=s22_baseline, compare=s22_compare, required=[],
        note="Two servicers' extracts (CSV). The graph matches pledges on verified registry titles and keeps lien "
             "ranks and release dates: one shared asset (ranks 1 and 2) and one shared sponsor. The spreadsheet "
             "address match also pairs a different unit in the same building and a pledge released before the "
             "new one began. Counsel review and enforceability (README) are out of scope.",
        method={"graph": "lending_collateral_overlap: same verified asset or same guarantor, in force at asOf, "
                         "scoped, with both lien ranks",
                "baseline": "spreadsheet reconciliation: normalized street address without unit, no dates"}),
}
