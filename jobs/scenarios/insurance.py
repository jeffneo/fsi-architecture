"""Insurance bundle (README fixture bundle: JSON claim, vehicle, repairer, payoutToken, site and policy, plus a treaty
layer CSV). Run s-insurance; ontology contracts/ontology/bundles/insurance.yaml.

Sources in seed/fixtures/bundles/insurance/:
  insurance.json      parties, corporate parents, payout tokens (from the payments vault: tokens, never account
                      numbers), vehicles, policies, insured sites, ports/utilities/suppliers with graded dependencies,
                      installed parts and claims (motor claims with repairer, vehicle and payout token; property claims
                      with incident, installed part and contractor evidence)
  treaty_layers.csv   one row per reinsurer placement: programme, treaty, layer, attachment, limit, share, inception,
                      expiry (the treaty spreadsheet)

Scenarios: S03 (organized claims fraud), S23 (catastrophe accumulation), S24 (treaty overlap), S36 (subrogation).
"""

from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

from jobs.scenarios.harness import Bundle, Comparator, rows

B = "insurance"
TENANT = "N"
OBSERVED = "2026-06-30T06:00:00Z"


def _ts(day: str | None) -> str | None:
    return f"{day}T00:00:00Z" if day else None


def _env(run: str, source: str, source_id: str, start: str, end: str | None = None, **extra) -> dict:
    return {"tenant": TENANT, "source": source, "sourceId": source_id, "version": 1, "observedAt": OBSERVED,
            "effectiveFrom": _ts(start), "effectiveTo": _ts(end), "run": run, **extra}


def _rel(run, source, sid, start, frm, to, end=None, **extra) -> dict:
    return _env(run, source, sid, start, end, fromId=frm, toId=to, **extra)


def prepare(fixtures: Path, run: str) -> dict[str, list[dict]]:
    d = json.loads((fixtures / "insurance.json").read_text())
    r: dict[str, list[dict]] = {}

    def add(table: str, rec: dict) -> None:
        r.setdefault(table, []).append(rec)

    for p in d["parties"]:
        add("in_parties", _env(run, "party-master", p["id"], p["effectiveFrom"], id=p["id"], name=p["name"],
                               partyType=p["partyType"]))
    for g in d["groupStructure"]:
        add("rel_insurance_group_parent_party_party",
            _rel(run, "group-structure", f"{g['child']}>{g['parent']}", g["effectiveFrom"], g["child"], g["parent"],
                 stakeBps=g["stakeBps"]))
    for t in d["payoutTokens"]:
        add("payout_tokens", _env(run, "payments-vault", t["token"], t["effectiveFrom"], id=t["token"],
                                  tokenType=t["tokenType"]))
        add("rel_payout_token_holder_payout_token_party",
            _rel(run, "payments-vault", f"{t['token']}>holder", t["effectiveFrom"], t["token"], t["holder"]))
    for v in d["vehicles"]:
        add("insured_vehicles", _env(run, "vehicle-register", v["id"], "2024-01-01", id=v["id"], vin=v["vin"],
                                     make=v["make"]))
    for s in d["sites"]:
        add("insured_sites", _env(run, "policy-admin", s["id"], "2024-01-01", id=s["id"], name=s["name"],
                                  region=s["region"], insuredValueMinor=s["insuredValueMinor"],
                                  currency=s["currency"], scope=s.get("scope")))
    for p in d["policies"]:
        add("insurance_policys", _env(run, "policy-admin", p["id"], p["inception"], p["expiry"], id=p["id"],
                                      lineOfBusiness=p["lineOfBusiness"], limitMinor=p["limitMinor"],
                                      currency=p["currency"], scope=p.get("scope")))
        add("rel_policy_held_by_insurance_policy_party",
            _rel(run, "policy-admin", f"{p['id']}>holder", p["inception"], p["id"], p["holder"], p["expiry"]))
        for s in p["sites"]:
            add("rel_policy_covers_site_insurance_policy_insured_site",
                _rel(run, "policy-admin", f"{p['id']}>{s}", p["inception"], p["id"], s, p["expiry"]))
    for i in d["infrastructure"]:
        add("cat_infrastructures", _env(run, "cat-exposure", i["id"], "2024-01-01", id=i["id"], kind=i["kind"],
                                        name=i["name"], region=i["region"], scope=i.get("scope")))
    infra = {i["id"] for i in d["infrastructure"]}
    for x in d["dependencies"]:
        table = "rel_cat_depends_on_infra" if x["from"] in infra else "rel_cat_depends_on_site"
        add(table, _rel(run, "cat-exposure", f"{x['from']}>{x['to']}", x["effectiveFrom"], x["from"], x["to"],
                        x["effectiveTo"], grade=x["grade"], dependency=x["dependency"]))
    for p in d["parts"]:
        add("installed_parts", _env(run, "parts-register", p["id"], "2024-01-01", id=p["id"],
                                    partModel=p["partModel"], batch=p["batch"], manufacturer=p["manufacturer"]))
    for c in d["claims"]:
        cid, rep = c["claimId"], c["reportedAt"]
        add("insurance_claims", _env(run, "claims", cid, rep, id=cid, lineOfBusiness=c["lineOfBusiness"],
                                     region=c["region"], lossDate=c["lossDate"], paidMinor=c["paidMinor"],
                                     currency=c["currency"], status=c["status"], paidAt=_ts(c["paidAt"]),
                                     adjusterNote=c["adjusterNote"] or None, scope=c.get("scope")))
        add("rel_claim_under_policy_insurance_claim_insurance_policy",
            _rel(run, "claims", f"{cid}>policy", rep, cid, c["policyId"]))
        add("rel_claim_by_claimant_insurance_claim_party", _rel(run, "claims", f"{cid}>claimant", rep, cid,
                                                                c["claimant"]))
        if c.get("repairer"):
            add("rel_claim_repaired_by_insurance_claim_party", _rel(run, "claims", f"{cid}>repairer", rep, cid,
                                                                    c["repairer"]))
        if c.get("vehicle"):
            add("rel_claim_vehicle_insurance_claim_insured_vehicle", _rel(run, "claims", f"{cid}>vehicle", rep, cid,
                                                                          c["vehicle"]))
        if c.get("payoutToken"):
            add("rel_claim_paid_to_insurance_claim_payout_token", _rel(run, "claims", f"{cid}>payout", rep, cid,
                                                                       c["payoutToken"]))
        inc = c.get("incident")
        if inc:
            add("loss_incidents", _env(run, "claims", inc["id"], inc["occurredOn"], id=inc["id"],
                                       incidentType=inc["incidentType"], occurredOn=inc["occurredOn"],
                                       scope=c.get("scope")))
            add("rel_claim_incident_insurance_claim_loss_incident", _rel(run, "claims", f"{cid}>incident", rep, cid,
                                                                         inc["id"]))
            add("rel_incident_part_loss_incident_installed_part",
                _rel(run, "claims", f"{inc['id']}>part", inc["occurredOn"], inc["id"], inc["part"]))
            add("rel_incident_work_by_loss_incident_party",
                _rel(run, "claims", f"{inc['id']}>contractor", inc["occurredOn"], inc["id"], inc["contractor"],
                     evidence=inc["contractorEvidence"], invoiceId=inc["invoiceId"]))
    with (fixtures / "treaty_layers.csv").open(newline="") as f:
        layers = list(csv.DictReader(f))
    progs, lays = {}, {}
    for x in layers:
        scope = x["scope"] or None
        if x["program"] not in progs:
            progs[x["program"]] = _env(run, "treaty-register", x["program"], "2025-01-01", id=x["program"],
                                       name=x["programName"], retentionMinor=x["retentionMinor"],
                                       topMinor=x["topMinor"], currency=x["currency"], scope=scope)
            add("rel_program_ceded_by_reinsurance_program_party",
                _rel(run, "treaty-register", f"{x['program']}>cedent", "2025-01-01", x["program"], x["cedent"]))
        if x["layer"] not in lays:
            lays[x["layer"]] = _env(run, "treaty-register", x["layer"], x["inception"], x["expiry"], id=x["layer"],
                                    treatyId=x["treaty"], attachmentMinor=x["attachmentMinor"],
                                    limitMinor=x["limitMinor"], currency=x["currency"], scope=scope)
            add("rel_layer_of_program_treaty_layer_reinsurance_program",
                _rel(run, "treaty-register", f"{x['layer']}>program", x["inception"], x["layer"], x["program"],
                     x["expiry"]))
        add("rel_layer_placed_with_treaty_layer_party",
            _rel(run, "treaty-register", f"{x['layer']}>{x['reinsurer']}", x["inception"], x["layer"],
                 x["reinsurer"], x["expiry"], shareBps=x["shareBps"]))
    r["reinsurance_programs"] = list(progs.values())
    r["treaty_layers"] = list(lays.values())
    return {t: rows(B, t, rs) for t, rs in r.items()}


def _visible(r: dict, scopes: list[str]) -> bool:
    return r.get("scope", "") in ("", *scopes)


def _index(rows_: list[dict]) -> dict:
    return {r["id"]: r for r in rows_}


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days


# ---------------------------------------------------------------- S03 · Organized claims fraud
def s03_graph(ctx, p: dict) -> dict:
    out = ctx.tool("ins_claim_links", tenant=TENANT, claimId=p["claimId"], asOf=p["asOf"], scopes=p["scopes"])
    if not out:
        return {"visible": False}
    r = out[0]
    groups: dict[tuple, list[dict]] = {}
    for x in r["links"]:
        groups.setdefault((x["via"], x["key"]), []).append(x)
    links = []
    for (via, key), xs in sorted(groups.items()):
        same = 1 + sum(1 for x in xs if x["otherRepairer"] == r["repairer"])
        links.append({"via": via, "key": key, "claims": sorted({x["other"] for x in xs}),
                      "repairerShareBps": same * 10000 // r["repairerVolume"]})
    return {"visible": True, "claimId": r["claimId"], "repairer": r["repairer"], "flagged": bool(links),
            "links": links}


def s03_baseline(t: dict, p: dict) -> dict:
    """The existing claim score, one claim at a time: +1 paid over 10,000.00, +1 reported more than 30 days after
    the loss, +1 loss within 60 days of policy inception; referred at 2 or more. Scopes apply."""
    c = _index(t["insurance_claims"]).get(p["claimId"])
    if c is None or not _visible(c, p["scopes"]):
        return {"visible": False}
    pol = {x["fromId"]: x["toId"] for x in t["rel_claim_under_policy_insurance_claim_insurance_policy"]}[c["id"]]
    inception = _index(t["insurance_policys"])[pol]["effectiveFrom"]
    score = (int(c["paidMinor"]) > 1000000) + (_days(c["lossDate"], c["effectiveFrom"]) > 30) + \
        (_days(inception, c["lossDate"]) < 60)
    return {"visible": True, "flagged": score >= 2, "score": score}


def s03_compare(cases: dict) -> dict:
    """README: 'Compare confirmed rings per 100 referrals and legitimate claims delayed against existing claim
    scores.' Per method over the four cases: ring claims referred (truth flagged) and legitimate claims delayed
    (referred, truth not flagged)."""
    def score(which: str) -> dict:
        return {"ringClaimsReferred": sum(1 for c in cases.values() if c["truth"].get("flagged")
                                          and c[which].get("flagged")),
                "legitimateDelayed": sum(1 for c in cases.values() if not c["truth"].get("flagged")
                                         and c[which].get("flagged"))}
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------------------------------------------------------------- S23 · Catastrophe accumulation
VALIDATED = ("A", "B")


def s23_graph(ctx, p: dict) -> dict:
    out = ctx.tool("ins_cat_accumulation", tenant=TENANT, infraId=p["infraId"], asOf=p["asOf"], scopes=p["scopes"])
    if not out:
        return {"visible": False}
    sites = out[0]["sites"]
    ok = [s for s in sites if s["grade"] in VALIDATED]
    return {"visible": True,
            "sites": sorted(({"site": s["site"], "grade": s["grade"], "via": s["via"]} for s in ok),
                            key=lambda s: s["site"]),
            "unvalidated": sorted(s["site"] for s in sites if s["grade"] not in VALIDATED),
            "siteCount": len(ok),
            # one figure per site: the largest overlapping policy limit, capped at the insured value; never a sum
            "exposureMinor": sum(min(s["insuredValueMinor"], s["maxLimitMinor"] or 0) for s in ok)}


def s23_baseline(t: dict, p: dict) -> dict:
    """Geographic aggregation: every visible insured site in the infrastructure's region, exposure as the sum of the
    limits of the policies covering them (overlapping limits added). No dependency data, no dates."""
    i = _index(t["cat_infrastructures"]).get(p["infraId"])
    if i is None or not _visible(i, p["scopes"]):
        return {"visible": False}
    sites = sorted(s["id"] for s in t["insured_sites"] if s["region"] == i["region"] and _visible(s, p["scopes"]))
    pols = _index(t["insurance_policys"])
    limits = sum(int(pols[c["fromId"]]["limitMinor"]) for c in t["rel_policy_covers_site_insurance_policy_insured_site"]
                 if c["toId"] in sites and _visible(pols[c["fromId"]], p["scopes"]))
    return {"visible": True, "sites": [{"site": s, "grade": None, "via": [s, i["region"]]} for s in sites],
            "unvalidated": [], "siteCount": len(sites), "exposureMinor": limits}


def s23_compare(cases: dict) -> dict:
    """README: 'Compare validated affected sites ... with geographic aggregation.' Per method: validated affected
    sites found, missed, and reported but not validated-affected."""
    def score(which: str) -> dict:
        f = m = x = 0
        for c in cases.values():
            truth = {s["site"] for s in c["truth"].get("sites", [])}
            got = {s["site"] for s in c[which].get("sites", [])}
            f, m, x = f + len(truth & got), m + len(truth - got), x + len(got - truth)
        return {"found": f, "missed": m, "falseSites": x}
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------------------------------------------------------------- S24 · Treaty overlap
def _gaps(start: int, top: int, layers: list[dict]) -> list[list[int]]:
    """Walk layers in waterfall order: a gap wherever a layer attaches above the cover reached so far."""
    gaps, cursor = [], start
    for lay in layers:
        if lay["attachmentMinor"] > cursor:
            gaps.append([cursor, lay["attachmentMinor"]])
        cursor = max(cursor, lay["attachmentMinor"] + lay["limitMinor"])
    if cursor < top:
        gaps.append([cursor, top])
    return gaps


def s24_graph(ctx, p: dict) -> dict:
    out = ctx.tool("ins_treaty_program", tenant=TENANT, programId=p["programId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    if not out:
        return {"visible": False}
    r = out[0]
    layers = {}
    for x in r["placements"]:
        layers.setdefault(x["layer"], {"layer": x["layer"], "attachmentMinor": x["attachmentMinor"],
                                       "limitMinor": x["limitMinor"]})
    waterfall = sorted(layers.values(), key=lambda lay: (lay["attachmentMinor"], lay["layer"]))
    cedent = set(r["cedentGroup"])
    returns = sorted(({"layer": x["layer"], "reinsurer": x["reinsurer"],
                       "group": min(cedent & set(x["reinsurerGroup"])), "shareBps": x["shareBps"]}
                      for x in r["placements"] if cedent & set(x["reinsurerGroup"])),
                     key=lambda x: (x["layer"], x["reinsurer"]))
    return {"visible": True, "waterfall": [lay["layer"] for lay in waterfall],
            "gaps": _gaps(r["retentionMinor"], r["topMinor"], waterfall), "returnsToGroup": returns}


def s24_baseline(t: dict, p: dict) -> dict:
    """Treaty spreadsheet: layers in sheet row order (gaps checked row to row), expiry not tracked, and a reinsurer
    counted as returning exposure to the group when its name carries the cedent's brand. Scopes apply."""
    prog = _index(t["reinsurance_programs"]).get(p["programId"])
    if prog is None or not _visible(prog, p["scopes"]):
        return {"visible": False}
    lay_prog = {x["fromId"]: x["toId"] for x in t["rel_layer_of_program_treaty_layer_reinsurance_program"]}
    names = {x["id"]: x["name"] for x in t["in_parties"]}
    cedent = {x["fromId"]: x["toId"] for x in t["rel_program_ceded_by_reinsurance_program_party"]}[prog["id"]]
    brand = names[cedent].split()[0]
    layers = [{"layer": x["id"], "attachmentMinor": int(x["attachmentMinor"]), "limitMinor": int(x["limitMinor"])}
              for x in t["treaty_layers"] if lay_prog[x["id"]] == prog["id"]]
    gaps, cursor = [], int(prog["retentionMinor"])
    for lay in layers:  # row to row: the previous row's exhaustion point is the next row's expected attachment
        if lay["attachmentMinor"] > cursor:
            gaps.append([cursor, lay["attachmentMinor"]])
        cursor = lay["attachmentMinor"] + lay["limitMinor"]
    if cursor < int(prog["topMinor"]):
        gaps.append([cursor, int(prog["topMinor"])])
    returns = sorted(({"layer": x["fromId"], "reinsurer": x["toId"], "group": cedent, "shareBps": int(x["shareBps"])}
                      for x in t["rel_layer_placed_with_treaty_layer_party"]
                      if lay_prog[x["fromId"]] == prog["id"] and brand in names[x["toId"]]),
                     key=lambda x: (x["layer"], x["reinsurer"]))
    return {"visible": True, "waterfall": [lay["layer"] for lay in layers], "gaps": gaps, "returnsToGroup": returns}


def s24_compare(cases: dict) -> dict:
    """README: 'Compare verified gaps ... with treaty spreadsheets. Respect waterfall order.' Findings are gaps
    (bands) and returns to the cedent's group (layer, reinsurer): found, missed and false, over the four cases."""
    def items(v: dict) -> set:
        return {("gap", *g) for g in v.get("gaps", [])} | \
            {("return", x["layer"], x["reinsurer"]) for x in v.get("returnsToGroup", [])}

    def score(which: str) -> dict:
        f = m = x = 0
        for c in cases.values():
            truth, got = items(c["truth"]), items(c[which])
            f, m, x = f + len(truth & got), m + len(truth - got), x + len(got - truth)
        return {"found": f, "missed": m, "falseFindings": x}
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------------------------------------------------------------- S36 · Subrogation recovery
def s36_graph(ctx, p: dict) -> dict:
    out = ctx.tool("ins_subrogation_leads", tenant=TENANT, claimId=p["claimId"], asOf=p["asOf"], scopes=p["scopes"])
    if not out:
        return {"visible": False}
    r = out[0]
    groups: dict[tuple, set] = {}
    for x in r["links"]:
        groups.setdefault((x["basis"], x["key"]), set()).add(x["other"])
    return {"visible": True, "paid": r["paid"],
            "leads": [{"basis": b, "key": k, "claims": sorted(v)} for (b, k), v in sorted(groups.items())]}


def s36_baseline(t: dict, p: dict) -> dict:
    """Manual sampling: a reviewer reads the claim's adjuster note, and for each panel contractor named in it lists
    the other paid claims whose notes name the same contractor. No invoices, no parts, no payment dates; scopes
    apply."""
    claims = _index(t["insurance_claims"])
    c = claims.get(p["claimId"])
    if c is None or not _visible(c, p["scopes"]):
        return {"visible": False}
    contractors = {x["toId"] for x in t["rel_incident_work_by_loss_incident_party"]}
    names = sorted(x["name"].removesuffix(" Ltd") for x in t["in_parties"] if x["id"] in contractors)
    leads = []
    for n in names:
        if n in c["adjusterNote"]:
            others = sorted(o["id"] for o in claims.values() if o["id"] != c["id"] and o["status"] == "paid"
                            and _visible(o, p["scopes"]) and n in o["adjusterNote"])
            if others:
                leads.append({"basis": "contractor", "key": n, "claims": others})
    return {"visible": True, "paid": c["status"] == "paid", "leads": leads}


def s36_compare(cases: dict) -> dict:
    """README: 'Compare ... referral precision with manual sampling.' Claims referred as sharing a liable contractor
    or part: correct referrals and wrong referrals, over the four cases."""
    def claims(v: dict) -> set:
        return {x for lead in v.get("leads", []) for x in lead["claims"]}

    def score(which: str) -> dict:
        ok = bad = 0
        for c in cases.values():
            truth, got = claims(c["truth"]), claims(c[which])
            ok, bad = ok + len(truth & got), bad + len(got - truth)
        return {"correctReferrals": ok, "wrongReferrals": bad}
    return {"graph": score("graph"), "baseline": score("baseline")}


BUNDLE = Bundle(name=B, prepare=prepare)
COMPARATORS = {
    "S03": Comparator(
        "S03", graph=s03_graph, baseline=s03_baseline, compare=s03_compare, required=[],
        note="Claims JSON. Two suspicious combinations: one repairer's claims from unrelated claimants all paid to "
             "one third party's token, and one vehicle claimed under two policies. A high-volume legitimate "
             "repairer paid directly to its own token is not flagged; the claim score delays one of its large, late "
             "claims and misses the ring. Daily batch ingestion, document search and model scores (T35) are not "
             "used.",
        method={"graph": "ins_claim_links: shared payout token (not the repairer's or claimant's own) or vehicle "
                         "across claimants, dated and scoped, with the repairer's regional volume",
                "baseline": "existing claim score: amount, reporting delay, policy age; refer at 2"}),
    "S23": Comparator(
        "S23", graph=s23_graph, baseline=s23_baseline, compare=s23_compare, required=[],
        note="Sites, policies and graded dependencies in the insurance JSON. The graph finds a contingent "
             "dependency through an inland supplier and keeps an inferred (grade C) dependency apart; exposure "
             "takes the largest overlapping limit per site, capped at insured value. Regional aggregation adds "
             "overlapping limits and counts region-mates. Hazard model outputs (Parquet, R) are not used.",
        method={"graph": "ins_cat_accumulation: direct and contingent dependencies up to 3 hops, best grade, "
                         "dated and scoped",
                "baseline": "geographic aggregation: sites in the region, sum of policy limits"}),
    "S24": Comparator(
        "S24", graph=s24_graph, baseline=s24_baseline, compare=s24_compare, required=[],
        note="Treaty layer CSV plus corporate parents. The graph orders layers by attachment, drops expired "
             "layers and follows reinsurer parents: one reinsurer returns exposure to the cedent's own group, and "
             "an expired layer leaves a gap. The spreadsheet checks rows in sheet order, ignores expiry and matches "
             "on names. Policy-to-layer allocation and treaty-engine calculations (README) are out of scope.",
        method={"graph": "ins_treaty_program: in-force layers in waterfall order, reinsurer and cedent groups up to "
                         "4 parents",
                "baseline": "treaty spreadsheet: row order, no expiry, cedent brand in reinsurer name"}),
    "S36": Comparator(
        "S36", graph=s36_graph, baseline=s36_baseline, compare=s36_compare, required=[],
        note="Property claims in the insurance JSON. The graph links paid claims through an invoiced contractor or "
             "a shared part batch, as of the payment date; note-only contractor mentions do not count. Reading "
             "adjuster notes pairs a similarly named contractor and a claim paid later. Liability is not "
             "established and note extraction (T69) is not run.",
        method={"graph": "ins_subrogation_leads: invoiced contractor or shared part batch, paid by asOf, scoped",
                "baseline": "manual sampling: contractor names in adjuster notes"}),
}
