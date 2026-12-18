"""Funds and ratings bundle (README fixture bundle: Parquet fund, underlying, weight, guarantee, tranche, pool,
servicer; demonstration: "Two paths reach one instrument. Preserve one economic position."). Run s-funds; ontology
contracts/ontology/bundles/funds.yaml.

Sources in seed/fixtures/bundles/funds/, all Apache Parquet (pyarrow), every record with source, observedAt,
effectiveFrom, effectiveTo and, where it can be restricted, scope:
  parties, securities, corporate_parents          the legal-entity and instrument masters (core Party, Security)
  guarantees, watchlist                           S07: bond guarantees; the analysts' manual watchlist (baseline only)
  platforms, strategies, advisers, firm_platforms,
  permits, listings, adviser_usage                S25: distribution permissions and CRM/platform activity
  deals, trustee_reports, servicer_aliases        S26: trustee snapshots by reporting date; servicer alias table
  holdings, disclosures                           S34/S38: fund, underlying, weight, market value; vehicle disclosures
  financing, clearing                             S34: the treasury's daily financing file; clearing arrangements
  mandates, mandate_rules, exclusion_rules,
  activity_exposure, exceptions                   S38: mandate rules by version, issuer activity, approved exceptions

Baselines read only the source rows (the loaded tables, plus the incumbent artefacts the graph never loads: the
watchlist and the financing file's broker-group column). Scenarios: S07, S25, S26, S34, S38.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from functools import cache
from pathlib import Path

import pyarrow.parquet as pq

from jobs.scenarios.harness import FIXTURES, Bundle, Comparator, rows

TENANT = "N"
B = "funds"
STALE_DAYS = 90  # S38: a pooled vehicle's holdings disclosure older than this is stale


def _iso(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(v, date):
        return v.isoformat()
    return v


@cache
def _read(fixtures: Path, name: str) -> tuple[dict, ...]:
    return tuple({k: _iso(v) for k, v in r.items()} for r in pq.read_table(fixtures / f"{name}.parquet").to_pylist())


def src(name: str) -> tuple[dict, ...]:
    """A source file's records (timestamps as ISO strings), for baselines."""
    return _read(FIXTURES / B, name)


def _env(run: str, r: dict, source_id: str, **extra) -> dict:
    return {"tenant": TENANT, "source": r["source"], "sourceId": source_id, "version": 1,
            "observedAt": r["observedAt"], "effectiveFrom": r["effectiveFrom"], "effectiveTo": r["effectiveTo"],
            "run": run, **extra}


def _rel(run: str, r: dict, frm: str, to: str, **extra) -> dict:
    return _env(run, r, f"{frm}>{to}@{r['effectiveFrom']}", fromId=frm, toId=to, **extra)


def prepare(fixtures: Path, run: str) -> dict[str, list[dict]]:
    f = {p.stem: _read(fixtures, p.stem) for p in sorted(fixtures.glob("*.parquet"))}
    t: dict[str, list[dict]] = {}

    def put(table: str, recs: list[dict]) -> None:
        t[table] = rows(B, table, recs)

    put("fd_core_party", [_env(run, r, r["id"], id=r["id"], name=r["name"], partyType=r["partyType"])
                          for r in f["parties"]])
    put("fd_core_security", [_env(run, r, r["id"], id=r["id"]) for r in f["securities"]])
    pfs = sorted({r["portfolioId"] for r in f["holdings"]} | {r["vehiclePortfolioId"] for r in f["securities"]
                                                              if r["vehiclePortfolioId"]})
    base = f["holdings"][0]
    put("fd_core_portfolio", [_env(run, {**base, "effectiveFrom": "2025-01-01T00:00:00Z", "effectiveTo": None}, p,
                                   id=p) for p in pfs])
    put("fd_core_snapshot", [_env(run, r, r["id"], id=r["id"], publishedAt=r["publishedAt"])
                             for r in f["disclosures"]])
    put("fd_core_position", [_env(run, r, r["positionId"], id=r["positionId"], marketValueMinor=r["marketValueMinor"],
                                  currency=r["currency"]) for r in f["holdings"]])
    put("fd_core_rel_security_issued_by", [_rel(run, r, r["id"], r["issuerId"]) for r in f["securities"]
                                           if r["issuerId"]])
    put("fd_core_rel_portfolio_has", [_rel(run, r, r["portfolioId"], r["positionId"]) for r in f["holdings"]])
    put("fd_core_rel_position_in", [_rel(run, r, r["positionId"], r["securityId"]) for r in f["holdings"]])
    put("fd_core_rel_position_in_snapshot", [_rel(run, r, r["positionId"], r["snapshotId"]) for r in f["holdings"]
                                             if r["snapshotId"]])
    put("rel_fd_corporate_parent", [_rel(run, r, r["childId"], r["parentId"], stakeBps=r["stakeBps"],
                                         controlVerified=r["controlVerified"], basis=r["basis"])
                                    for r in f["corporate_parents"]])
    # S07
    put("bond_guarantees", [_env(run, r, r["id"], id=r["id"], scope=r["scope"], guaranteeType=r["guaranteeType"],
                                 coverageBps=r["coverageBps"], termsRef=r["termsRef"]) for r in f["guarantees"]])
    put("rel_backed_by_guarantee_security_bond_guarantee", [_rel(run, r, r["issueId"], r["id"])
                                                            for r in f["guarantees"]])
    put("rel_guarantee_provider_bond_guarantee_party", [_rel(run, r, r["id"], r["guarantorId"])
                                                        for r in f["guarantees"]])
    # S25
    put("distribution_platforms", [_env(run, r, r["id"], id=r["id"], scope=r["scope"], name=r["name"])
                                   for r in f["platforms"]])
    put("investment_strategys", [_env(run, r, r["id"], id=r["id"], name=r["name"]) for r in f["strategies"]])
    put("rel_advises_at_party_party", [_rel(run, r, r["adviserId"], r["firmId"], segment=r["segment"])
                                       for r in f["advisers"]])
    put("rel_accesses_platform_party_distribution_platform", [_rel(run, r, r["firmId"], r["platformId"])
                                                              for r in f["firm_platforms"]])
    put("rel_distribution_permit_security_distribution_platform", [
        _rel(run, r, r["productId"], r["platformId"], segment=r["segment"]) for r in f["permits"]])
    put("rel_listed_on_platform_security_distribution_platform", [_rel(run, r, r["productId"], r["platformId"])
                                                                  for r in f["listings"]])
    put("rel_follows_strategy_security_investment_strategy", [_rel(run, r, r["id"], r["strategyId"])
                                                              for r in f["securities"] if r["strategyId"]])
    put("rel_adviser_uses_product_party_security", [_rel(run, r, r["adviserId"], r["productId"])
                                                    for r in f["adviser_usage"]])
    # S26: trustee snapshots. One POOL_CONTAINS per report line, in force until the pool's next report; servicer names
    # resolved through the alias table (an unresolved name is left unlinked, never guessed).
    put("securitization_deals", [_env(run, r, r["id"], id=r["id"], scope=r["scope"], name=r["name"],
                                      primaryServicerName=r["primaryServicerName"]) for r in f["deals"]])
    put("collateral_pools", [_env(run, r, r["poolId"], id=r["poolId"], scope=r["scope"], name=f"{r['name']} pool")
                             for r in f["deals"]])
    put("rel_backed_by_pool_securitization_deal_collateral_pool", [_rel(run, r, r["id"], r["poolId"])
                                                                   for r in f["deals"]])
    put("rel_tranche_of_security_securitization_deal", [_rel(run, r, r["id"], r["dealId"]) for r in f["securities"]
                                                        if r["dealId"]])
    reports = sorted(f["trustee_reports"], key=lambda r: (r["poolId"], r["reportDate"], r["assetId"]))
    dates = {}
    for r in reports:
        dates.setdefault(r["poolId"], sorted({x["reportDate"] for x in reports if x["poolId"] == r["poolId"]}))
    first = {}
    for r in reports:
        first.setdefault(r["assetId"], r)
    put("pooled_assets", [_env(run, r, a, id=a, assetType=r["assetType"]) for a, r in sorted(first.items())])
    contains = []
    for r in reports:
        later = [d for d in dates[r["poolId"]] if d > r["reportDate"]]
        contains.append({**_env(run, r, f"{r['poolId']}>{r['assetId']}@{r['reportDate']}", fromId=r["poolId"],
                                toId=r["assetId"], balanceMinor=r["balanceMinor"], reportDate=r["reportDate"]),
                         "effectiveTo": f"{later[0]}T00:00:00Z" if later else None})
    put("rel_pool_contains_collateral_pool_pooled_asset", contains)
    alias = {r["name"]: r["servicerId"] for r in f["servicer_aliases"]}
    serviced = {}
    for r in reports:  # the latest report's servicer name per asset; in force from the first report naming it
        sid = alias.get(r["servicerName"])
        prev = serviced.get(r["assetId"])
        if sid and (prev is None or prev[1] != sid):
            serviced[r["assetId"]] = (r, sid)
    put("rel_asset_serviced_by_pooled_asset_party", [_rel(run, r, a, sid, reportedName=r["servicerName"])
                                                     for a, (r, sid) in sorted(serviced.items())])
    # S34
    agreements = {}
    for r in f["financing"]:
        agreements.setdefault(r["agreementId"], r)
    put("financing_agreements", [_env(run, r, a, id=a, scope=r["scope"], agreementType=r["agreementType"])
                                 for a, r in sorted(agreements.items())])
    put("rel_financed_under_position_financing_agreement", [_rel(run, r, r["positionId"], r["agreementId"])
                                                            for r in f["financing"]])
    put("rel_financing_counterparty_financing_agreement_party", [_rel(run, r, a, r["brokerId"])
                                                                 for a, r in sorted(agreements.items())])
    put("rel_clears_through_party_party", [_rel(run, r, r["brokerId"], r["clearingMemberId"]) for r in f["clearing"]])
    # S38
    put("investment_mandates", [_env(run, r, r["id"], id=r["id"], scope=r["scope"], name=r["name"])
                                for r in f["mandates"]])
    put("rel_mandate_governs_investment_mandate_portfolio", [_rel(run, r, r["id"], r["portfolioId"])
                                                             for r in f["mandates"]])
    put("exclusion_rules", [_env(run, r, r["id"], id=r["id"], ruleId=r["ruleId"], ruleVersion=r["ruleVersion"],
                                 thresholdBps=r["thresholdBps"]) for r in f["exclusion_rules"]])
    acts = {r["activityId"]: r for r in f["exclusion_rules"]}
    put("restricted_activitys", [_env(run, r, a, id=a, name=r["activityName"], effectiveFrom="2025-01-01T00:00:00Z",
                                      effectiveTo=None) for a, r in sorted(acts.items())])
    put("rel_rule_excludes_exclusion_rule_restricted_activity", [_rel(run, r, r["id"], r["activityId"])
                                                                 for r in f["exclusion_rules"]])
    put("rel_mandate_applies_investment_mandate_exclusion_rule", [
        _rel(run, {**m, "effectiveFrom": v["effectiveFrom"], "effectiveTo": v["effectiveTo"]}, m["mandateId"],
             v["id"]) for m in f["mandate_rules"] for v in f["exclusion_rules"] if v["ruleId"] == m["ruleId"]])
    put("rel_activity_exposure_party_restricted_activity", [
        _rel(run, r, r["issuerId"], r["activityId"], revenueBps=r["revenueBps"]) for r in f["activity_exposure"]])
    put("rel_vehicle_for_security_portfolio", [_rel(run, r, r["id"], r["vehiclePortfolioId"])
                                               for r in f["securities"] if r["vehiclePortfolioId"]])
    put("mandate_exceptions", [_env(run, r, r["id"], id=r["id"], scope=r["scope"], reason=r["reason"],
                                    approvedBy=r["approvedBy"]) for r in f["exceptions"]])
    put("rel_mandate_grants_exception_investment_mandate_mandate_exception", [
        _rel(run, r, r["mandateId"], r["id"]) for r in f["exceptions"]])
    put("rel_exception_under_mandate_exception_exclusion_rule", [_rel(run, r, r["id"], r["ruleVersionId"])
                                                                 for r in f["exceptions"]])
    put("rel_exception_for_mandate_exception_party", [_rel(run, r, r["id"], r["issuerId"]) for r in f["exceptions"]])
    return t


# ---------- helpers for baselines ----------
def _at(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def _in_force(r: dict, as_of: str) -> bool:
    return _at(r["effectiveFrom"]) <= _at(as_of) and (not r["effectiveTo"] or _at(r["effectiveTo"]) > _at(as_of))


def _visible(r: dict, scopes: list[str]) -> bool:
    return not r.get("scope") or r["scope"] in scopes


def _ids(result: dict, key: str, field: str) -> set:
    return {x[field] for x in result.get(key, [])}


# ---------- S07 · Guarantee and support chains ----------
def s07_graph(ctx, p: dict) -> dict:
    out = ctx.tool("fd_guarantor_affected_issues", tenant=TENANT, guarantorId=p["guarantorId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    return {"issues": [{"issueId": r["issueId"], "support": sorted({x["support"] for x in r["paths"]})}
                       for r in out]}


def s07_baseline(t: dict, p: dict) -> dict:
    """The manual watchlist: issues an analyst has filed under the guarantor, as the list stood on the date (addedOn),
    within the persona's scopes. No contract or group traversal."""
    day = p["asOf"][:10]
    hits = sorted({r["issueId"] for r in src("watchlist") if r["guarantorId"] == p["guarantorId"]
                   and r["addedOn"] <= day and _visible(r, p["scopes"])})
    return {"issues": [{"issueId": i, "support": ["watchlist"]} for i in hits]}


def s07_compare(cases: dict) -> dict:
    """README: 'Measure affected issue recall and irrelevant referrals.'"""
    def score(which):
        missed = sum(len(_ids(c["truth"], "issues", "issueId") - _ids(c[which], "issues", "issueId"))
                     for c in cases.values())
        irrelevant = sum(len(_ids(c[which], "issues", "issueId") - _ids(c["truth"], "issues", "issueId"))
                         for c in cases.values())
        return {"missedIssues": missed, "irrelevantReferrals": irrelevant}
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------- S25 · Distribution intelligence ----------
def s25_graph(ctx, p: dict) -> dict:
    out = ctx.tool("fd_adviser_opportunities", tenant=TENANT, productId=p["productId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    contacts: dict[str, list[str]] = {}
    for r in out:
        contacts.setdefault(r["adviserId"], []).append(
            f"{r['adviserId']} advises {r['segment']} clients at {r['firmId']}, which uses {r['platformId']}, where "
            f"{p['productId']} is approved for {r['segment']} clients; already uses "
            f"{', '.join(r['relatedProducts'])} ({r['strategyId']})")
    return {"contacts": [{"adviserId": a, "explanation": sorted(e)} for a, e in sorted(contacts.items())]}


def s25_baseline(t: dict, p: dict) -> dict:
    """CRM targeting: every adviser who uses a product of the same strategy, wherever and whenever; no platform,
    segment or date check. The CRM's own access rules hide activity reported only through a platform the persona
    cannot see."""
    strat = {r["fromId"]: r["toId"] for r in t["rel_follows_strategy_security_investment_strategy"]}
    hidden = {r["id"] for r in t["distribution_platforms"] if not _visible(r, p["scopes"])}
    listed: dict[str, set] = {}
    for r in t["rel_listed_on_platform_security_distribution_platform"]:
        listed.setdefault(r["fromId"], set()).add(r["toId"])
    want = strat.get(p["productId"])
    contacts: dict[str, list[str]] = {}
    for r in t["rel_adviser_uses_product_party_security"]:
        q = r["toId"]
        if q == p["productId"] or strat.get(q) != want or (listed.get(q) and listed[q] <= hidden):
            continue
        contacts.setdefault(r["fromId"], []).append(f"CRM: uses {q} ({want})")
    return {"contacts": [{"adviserId": a, "explanation": sorted(e)} for a, e in sorted(contacts.items())]}


def s25_compare(cases: dict) -> dict:
    """Contacts proposed outside the mandate and distribution permissions (not in the truth), and eligible contacts
    missed. The README's qualified meetings and net flows need a live randomized trial."""
    def score(which):
        return {"ineligibleProposed": sum(len(_ids(c[which], "contacts", "adviserId")
                                              - _ids(c["truth"], "contacts", "adviserId")) for c in cases.values()),
                "eligibleMissed": sum(len(_ids(c["truth"], "contacts", "adviserId")
                                          - _ids(c[which], "contacts", "adviserId")) for c in cases.values())}
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------- S26 · Structured finance surveillance ----------
def s26_graph(ctx, p: dict) -> dict:
    out = ctx.tool("fd_servicer_exposure", tenant=TENANT, servicerId=p["servicerId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    deals = sorted({r["dealId"] for r in out})
    shared = sorted({r["assetId"] for r in out if set(r["alsoIn"]) & set(deals)})
    return {"deals": deals, "sharedAssets": shared}


def s26_baseline(t: dict, p: dict) -> dict:
    """Deal-by-deal search: each deal's primary servicer as its offering documents name it, matched to the servicer's
    legal name. No asset-level servicing, no alias resolution, no cross-deal asset IDs."""
    name = next(r["name"] for r in t["fd_core_party"] if r["id"] == p["servicerId"])
    deals = sorted(r["id"] for r in t["securitization_deals"] if r["primaryServicerName"] == name
                   and _visible(r, p["scopes"]) and _in_force(r, p["asOf"]))
    return {"deals": deals, "sharedAssets": []}


def s26_compare(cases: dict) -> dict:
    """README: 'Compare missed deals' (analyst time is not simulated)."""
    def missed(which):
        return sum(len(set(c["truth"]["deals"]) - set(c[which]["deals"])) for c in cases.values())
    return {"graph": {"missedDeals": missed("graph")}, "baseline": {"missedDeals": missed("baseline")}}


# ---------- S34 · Prime broker concentration ----------
def s34_graph(ctx, p: dict) -> dict:
    out = ctx.tool("fd_clearing_group_dependencies", tenant=TENANT, groupId=p["groupId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    positions = {r["positionId"]: r["marketValueMinor"] for r in out}  # one economic position, however many paths
    return {"agreements": sorted({r["agreementId"] for r in out}), "funds": sorted({r["portfolioId"] for r in out}),
            "positions": sorted(positions), "financedMinor": sum(positions.values())}


def s34_baseline(t: dict, p: dict) -> dict:
    """Broker totals from the daily financing file: agreements whose broker group (as the file states it) is the
    group, in force on the date, within the persona's scopes, summed per agreement line."""
    name = next(r["name"] for r in t["fd_core_party"] if r["id"] == p["groupId"])
    lines = [r for r in src("financing") if r["brokerGroup"] == name and _in_force(r, p["asOf"])
             and _visible(r, p["scopes"])]
    return {"agreements": sorted({r["agreementId"] for r in lines}), "funds": sorted({r["fundId"] for r in lines}),
            "positions": sorted({r["positionId"] for r in lines}),
            "financedMinor": sum(r["marketValueMinor"] for r in lines)}


def s34_compare(cases: dict) -> dict:
    """README: 'uncovered dependencies against broker totals': agreements that depend on the group but the method
    does not attribute to it, and the financed value it misstates."""
    def score(which):
        return {"uncoveredAgreements": sum(len(set(c["truth"]["agreements"]) - set(c[which]["agreements"]))
                                           for c in cases.values()),
                "financedMinorError": sum(abs(c["truth"]["financedMinor"] - c[which]["financedMinor"])
                                          for c in cases.values())}
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------- S38 · Mandate compliance ----------
def _stale(last: str, as_of: str) -> bool:
    return _at(as_of) - _at(last) > timedelta(days=STALE_DAYS)


def s38_graph(ctx, p: dict) -> dict:
    out = ctx.tool("fd_mandate_exclusion_review", tenant=TENANT, mandateId=p["mandateId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    if not out:
        return {"visible": False}
    r = out[0]
    reviews = sorted(({"issuerId": x["issuerId"], "vehicleId": x["vehicleId"], "exposureMinor": x["exposureMinor"],
                       "rule": f"{x['ruleId']}@v{x['ruleVersion']}", "exceptionId": x["exceptionId"]}
                      for x in r["reviews"]), key=lambda x: (x["issuerId"], x["vehicleId"] or ""))
    stale = sorted(v["vehicleId"] for v in r["vehicles"] if _stale(v["lastDisclosure"], p["asOf"]))
    return {"visible": True, "reviews": reviews, "staleDisclosures": stale}


def s38_baseline(t: dict, p: dict) -> dict:
    """Direct holdings screening: the mandate portfolio's own positions, issuer revenue against the rule version in
    force; no look-through into pooled vehicles, no exception register, no disclosure dates."""
    m = next((r for r in t["investment_mandates"] if r["id"] == p["mandateId"]), None)
    if m is None or not _visible(m, p["scopes"]) or not _in_force(m, p["asOf"]):
        return {"visible": False}
    pf = next(r["toId"] for r in t["rel_mandate_governs_investment_mandate_portfolio"] if r["fromId"] == m["id"])
    rules = [r for r in t["exclusion_rules"] if _in_force(r, p["asOf"])]
    excl = {r["fromId"]: r["toId"] for r in t["rel_rule_excludes_exclusion_rule_restricted_activity"]}
    issuer = {r["fromId"]: r["toId"] for r in t["fd_core_rel_security_issued_by"]}
    sec_of = {r["fromId"]: r["toId"] for r in t["fd_core_rel_position_in"]}
    mv = {r["id"]: int(r["marketValueMinor"]) for r in t["fd_core_position"]}
    revenue = {(r["fromId"], r["toId"]): int(r["revenueBps"]) for r in t["rel_activity_exposure_party_restricted_activity"]}
    reviews = []
    for h in t["fd_core_rel_portfolio_has"]:
        if h["fromId"] != pf or not _in_force(h, p["asOf"]):
            continue
        iss = issuer.get(sec_of[h["toId"]])
        for rule in rules:
            if iss and revenue.get((iss, excl[rule["id"]]), -1) >= int(rule["thresholdBps"]):
                reviews.append({"issuerId": iss, "vehicleId": None, "exposureMinor": mv[h["toId"]],
                                "rule": f"{rule['ruleId']}@v{rule['ruleVersion']}", "exceptionId": None})
    return {"visible": True, "reviews": sorted(reviews, key=lambda x: x["issuerId"]), "staleDisclosures": []}


def s38_compare(cases: dict) -> dict:
    """README: 'Compare confirmed exceptions and unexplained alerts with direct holdings screening.' Missed: a review
    the truth requires that the method does not raise. Unexplained: an alert the method raises without the exception
    or rule that explains it (not in the truth as raised)."""
    def key(x):
        return (x["issuerId"], x["vehicleId"])

    def score(which):
        missed = unexplained = 0
        for c in cases.values():
            truth = {key(x): x for x in c["truth"].get("reviews", [])}
            got = {key(x): x for x in c[which].get("reviews", [])}
            missed += len(set(truth) - set(got))
            unexplained += sum(1 for k, x in got.items() if truth.get(k) != x)
        return {"missedReviews": missed, "unexplainedAlerts": unexplained}
    return {"graph": score("graph"), "baseline": score("baseline")}


BUNDLE = Bundle(name=B, prepare=prepare)
COMPARATORS = {
    "S07": Comparator(
        "S07", graph=s07_graph, baseline=s07_baseline, compare=s07_compare, required=[],
        note="Parquet guarantees, issuer and group masters. The graph lists each issue once with contractual support "
             "(BondGuarantee) kept apart from verified group links; an unverified, inferred minority link is not "
             "support. The manual watchlist misses a third-party issue the guarantor guarantees and refers a "
             "name-alike. Filing-passage citations (T22, T69) are recorded as terms references only.",
        method={"graph": "fd_guarantor_affected_issues: guarantee contracts and verified-control parent chains "
                         "(≤3 hops), dated and scoped",
                "baseline": "manual watchlist filed under the guarantor, as it stood on the date"}),
    "S25": Comparator(
        "S25", graph=s25_graph, baseline=s25_baseline, compare=s25_compare, required=[],
        note="Parquet platforms, permits, listings and CRM usage. Only advisers whose segment the product is approved "
             "for on a platform their firm uses are proposed, each with an explanation path. Qualified meetings and "
             "net flows need a randomized field trial and are not simulated.",
        method={"graph": "fd_adviser_opportunities: adviser → firm → platform ← permit(segment) and a related-strategy "
                         "product listed there, dated and scoped",
                "baseline": "CRM targeting by strategy interest, no permission, segment or date check"}),
    "S26": Comparator(
        "S26", graph=s26_graph, baseline=s26_baseline, compare=s26_compare, required=[],
        note="Parquet trustee reports by reporting date, servicer alias table. The graph finds deals whose assets are "
             "sub-serviced by the disrupted servicer under aliases and a CMBS loan shared across deals; deal-by-deal "
             "search on the named primary servicer misses them. Cash-flow model hand-off is not simulated.",
        method={"graph": "fd_servicer_exposure: deal → pool → asset (latest trustee report in force) → resolved "
                         "servicer; cross-deal asset IDs",
                "baseline": "deal-by-deal search on the offering documents' primary servicer name"}),
    "S34": Comparator(
        "S34", graph=s34_graph, baseline=s34_baseline, compare=s34_compare, required=[],
        note="Parquet holdings and the daily financing file. A position financed under two agreements that both reach "
             "the clearing group is counted once (one economic position); a third-party broker that clears through "
             "the group is a dependency broker totals miss. Segregation terms are not modelled.",
        method={"graph": "fd_clearing_group_dependencies: position → agreement → broker → clearing member → "
                         "verified parents, dated and scoped; positions counted once",
                "baseline": "broker totals from the daily financing file by stated broker group"}),
    "S38": Comparator(
        "S38", graph=s38_graph, baseline=s38_baseline, compare=s38_compare, required=[],
        note="Parquet mandates, rule versions, exceptions and look-through holdings. Each review carries the rule "
             "version in force and any approved exception; a pooled vehicle's holdings are looked through and its "
             "stale disclosure flagged. The mandate engine hand-off (T16) is not run; T55 FDC3 is a separate "
             "adapter contract, not used by this comparator.",
        method={"graph": "fd_mandate_exclusion_review: mandate → portfolio → (pooled vehicle) → issuer → activity "
                         "under the rule version in force, with exceptions",
                "baseline": "direct holdings screening against the rule version in force"}),
}
