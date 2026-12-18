"""Core walkthrough bundle: S01, S02, S04 and S05 on the tiny A–G dataset (run demo42), read only.

No bundle YAML and no new data: the README says scenarios add fixtures "unless the A–G walkthrough already supplies
them", and these four questions are architectures A, B, F and C asked the scenario's way. The harness reads demo42's source
tables (graph.load.read_run) for the baselines; the graph side calls the core's canonical tools
(graph/generated/tools.json) through a persona gate that does what the gateway does: a tool that reads a label the
persona may not read (contracts/access/matrix.yaml) is refused before it runs, and the tenant comes from the caller.

Every case's params name the persona and tenant. Restricted cases use a core persona whose purpose does not allow the
answer (fraud analyst asking for ownership, data platform asking for issuer look-through) or the second tenant X,
whose analyst must not see tenant N's records even where IDs coincide (device D9).
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

from jobs.scenarios.harness import Bundle, Comparator

ROOT = Path(__file__).resolve().parents[2]
DEFINITION = "cf-control@1"          # the approved definition of control (architecture G)
MAX_DEVICE_DEGREE = 25               # services/alerts/evaluate.py: hubs above this degree are not expanded
LIMIT = 50


@cache
def _personas() -> dict:
    return json.loads((ROOT / "graph/generated/tools.json").read_text())


class NotPermitted(PermissionError):
    pass


class Gate:
    """The gateway's check, in front of ctx.tool: labels the persona may read, tenant from the caller."""

    def __init__(self, ctx, persona: str, tenant: str):
        self.ctx, self.tenant = ctx, tenant
        self.allowed = frozenset(_personas()["personas"][persona]["allow"])

    def readable(self, tool_id: str) -> bool:
        return set(_personas()["tools"][tool_id]["labels"]) <= self.allowed

    def run(self, tool_id: str, **params) -> list[dict]:
        if not self.readable(tool_id):
            raise NotPermitted(tool_id)
        return self.ctx.tool(tool_id, tenant=self.tenant, **params)


def _allows(persona: str, *labels: str) -> bool:
    return set(labels) <= set(_personas()["personas"][persona]["allow"])


def _in_force(r: dict, as_of: str) -> bool:
    """A source row in force at asOf (ISO strings in UTC 'Z' compare in time order)."""
    return r["effectiveFrom"] <= as_of and (r["effectiveTo"] == "" or r["effectiveTo"] > as_of)


# ---------- S01 · Mule networks ----------
def s01_graph(ctx, p: dict) -> dict:
    g = Gate(ctx, p["persona"], p["tenant"])
    try:
        direct = g.run("account_prior_cases", accountId=p["accountId"], asOf=p["asOf"], limit=LIMIT)
        net = g.run("account_device_network", accountId=p["accountId"], asOf=p["asOf"],
                    maxDeviceDegree=MAX_DEVICE_DEGREE, limit=LIMIT)
    except NotPermitted:
        return {"visible": False}
    cases = sorted(r["caseId"] for r in direct if r["known"])
    paths = sorted([p["accountId"], r["deviceId"], r["linkedAccountId"], r["caseId"]] for r in net
                    if not r["hub"] and r["caseId"] and r["known"])
    return {"visible": True, "flagged": bool(cases or paths), "directCases": cases, "devicePaths": paths}


def s01_baseline(t: dict, p: dict) -> dict:
    """Current rules: the payer's own confirmed cases known at decision time (velocity is not in the tiny data). The
    alert queue is the fraud team's: other purposes get nothing; rows are per tenant."""
    if not _allows(p["persona"], "Account", "Case"):
        return {"visible": False}
    cases = sorted(r["caseId"] for r in t["confirmations"]
                   if r["tenant"] == p["tenant"] and r["accountId"] == p["accountId"] and r["knownAt"] <= p["asOf"])
    return {"visible": True, "flagged": bool(cases), "directCases": cases, "devicePaths": []}


def _captured(cases: dict) -> dict:
    """Cases whose truth flags the account (a confirmed loss went through it) and the method flags too."""
    def n(which: str) -> int:
        return sum(1 for c in cases.values() if c["truth"].get("flagged") and c[which].get("flagged"))
    return {"graph": n("graph"), "baseline": n("baseline")}


# ---------- S02 · Beneficial ownership ----------
def s02_graph(ctx, p: dict) -> dict:
    g = Gate(ctx, p["persona"], p["tenant"])
    party = g.run("party_by_id", partyId=p["partyId"]) if g.readable("party_by_id") else []
    if not party:
        return {"visible": False}
    try:
        rows = g.run("ownership_paths", partyId=p["partyId"], asOf=p["asOf"], definitionId=DEFINITION, limit=LIMIT)
    except NotPermitted:
        return {"visible": False}
    owners = []
    for r in rows:
        owners.append({"owner": r["chain"][0], "path": r["chain"], "stakeBps": r["cumulativeStakeBps"],
                       "verifiedControl": all(h["verifiedControl"] for h in r["hops"]),
                       "circular": r["circular"], "docIds": [h["docId"] for h in r["hops"] if h["docId"]]})
    return {"visible": True, "owners": sorted(owners, key=lambda o: (o["owner"], o["path"]))}


def s02_baseline(t: dict, p: dict) -> dict:
    """The signed KYC file: the shareholder register's direct holders of the company as filed at asOf, one level. No
    look-through; reconstructing indirect owners is the analyst's manual work the question is about."""
    if not _allows(p["persona"], "Party", "OwnershipAssertion"):
        return {"visible": False}
    if not any(r["tenant"] == p["tenant"] and r["id"] == p["partyId"] for r in t["parties"]):
        return {"visible": False}
    rows = [r for r in t["ownership"] if r["tenant"] == p["tenant"] and r["ownedId"] == p["partyId"]
            and r["observedAt"] <= p["asOf"] and _in_force(r, p["asOf"])]
    latest: dict[str, dict] = {}
    for r in rows:
        if r["id"] not in latest or int(r["version"]) > int(latest[r["id"]]["version"]):
            latest[r["id"]] = r
    owners = [{"owner": r["ownerId"], "path": [r["ownerId"], p["partyId"]], "stakeBps": int(r["stakeBps"]),
               "verifiedControl": r["verifiedControl"] == "true", "circular": False,
               "docIds": [r["docId"]] if r["docId"] else []} for r in latest.values()]
    return {"visible": True, "owners": sorted(owners, key=lambda o: (o["owner"], o["path"]))}


def s02_compare(cases: dict) -> dict:
    """README: 'Track ... missed verified owners'. A verified owner: an owner in the truth whose whole path is
    verified control; missed when the method does not name that owner."""
    def missed(which: str) -> int:
        n = 0
        for c in cases.values():
            got = {o["owner"] for o in c[which].get("owners", [])}
            n += sum(1 for o in c["truth"].get("owners", []) if o["verifiedControl"] and o["owner"] not in got)
        return n
    return {"graph": missed("graph"), "baseline": missed("baseline")}


# ---------- S04 · Risk report lineage ----------
def s04_graph(ctx, p: dict) -> dict:
    g = Gate(ctx, p["persona"], p["tenant"])
    try:
        down = g.run("lineage_downstream", datasetId=p["datasetId"], asOf=p["asOf"])
        if not down:
            return {"visible": False}
        reps = g.run("reports_downstream", datasetIds=sorted(d["datasetId"] for d in down), asOf=p["asOf"])
    except NotPermitted:
        return {"visible": False}
    return {"visible": True,
            "reports": sorted(({"reportId": r["reportId"], "ownerTeamId": r["ownerTeamId"]} for r in reps),
                              key=lambda r: r["reportId"])}


def s04_baseline(t: dict, p: dict) -> dict:
    """Catalog search as it is today: the reports the changed dataset feeds directly, with their owners. One hop, no
    lineage through pipelines, no history (the catalog shows current lineage only)."""
    if not _allows(p["persona"], "Dataset", "Report", "Team"):
        return {"visible": False}
    if not any(r["tenant"] == p["tenant"] and r["id"] == p["datasetId"] for r in t["datasets"]):
        return {"visible": False}
    owner = {r["id"]: r["ownerTeamId"] for r in t["reports"] if r["tenant"] == p["tenant"]}
    reps = sorted({r["reportId"] for r in t["report_feeds"]
                   if r["tenant"] == p["tenant"] and r["datasetId"] == p["datasetId"]})
    return {"visible": True, "reports": [{"reportId": r, "ownerTeamId": owner.get(r)} for r in reps]}


def s04_compare(cases: dict) -> dict:
    """README: 'Count missed reports'. A report in the truth the method does not list."""
    def missed(which: str) -> int:
        n = 0
        for c in cases.values():
            got = {r["reportId"] for r in c[which].get("reports", [])}
            n += sum(1 for r in c["truth"].get("reports", []) if r["reportId"] not in got)
        return n
    return {"graph": missed("graph"), "baseline": missed("baseline")}


# ---------- S05 · Look-through concentration ----------
def s05_graph(ctx, p: dict) -> dict:
    g = Gate(ctx, p["persona"], p["tenant"])
    snap = g.run("exposure_snapshot", portfolioId=p["portfolioId"], asOf=p["asOf"], snapshotId="")
    sid = snap[0]["snapshotId"] if snap else None
    if not g.readable("group_exposure"):
        return {"visible": False}
    if sid is None:
        return {"visible": True, "snapshotId": None, "breaches": [], "unknownBps": 0}
    rows = g.run("group_exposure", portfolioId=p["portfolioId"], snapshotId=sid, asOf=p["asOf"],
                 definitionId=DEFINITION)
    total = rows[0]["totalMinor"] if rows else 0
    breaches, unknown = [], 0
    for r in rows:
        bps = r["groupMinor"] * 10000 // total
        if r["groupId"] is None:
            unknown += bps
        elif bps > p["limitBps"]:
            breaches.append({"groupId": r["groupId"], "bps": bps, "positionIds": sorted(r["positionIds"])})
    return {"visible": True, "snapshotId": sid, "breaches": sorted(breaches, key=lambda b: b["groupId"]),
            "unknownBps": unknown}


def s05_baseline(t: dict, p: dict) -> dict:
    """The holdings engine: the latest snapshot published by asOf, valued positions aggregated by direct issuer. No
    look-through to parents. Issuers are parties: a persona that may not read parties gets nothing."""
    if not _allows(p["persona"], "Portfolio", "Position", "Snapshot", "Security", "Party"):
        return {"visible": False}
    pub = {s["id"]: s["publishedAt"] for s in t["snapshots"] if s["tenant"] == p["tenant"]}
    pos = [r for r in t["positions"] if r["tenant"] == p["tenant"] and r["portfolioId"] == p["portfolioId"]
           and r["marketValueMinor"] != "" and pub.get(r["snapshotId"], "9999") <= p["asOf"]]
    if not pos:
        return {"visible": True, "snapshotId": None, "breaches": [], "unknownBps": 0}
    sid = max(pos, key=lambda r: (pub[r["snapshotId"]], r["snapshotId"]))["snapshotId"]
    pos = [r for r in pos if r["snapshotId"] == sid]
    issuer = {s["id"]: s["issuerId"] for s in t["securities"] if s["tenant"] == p["tenant"]}
    total = sum(int(r["marketValueMinor"]) for r in pos)
    by: dict[str | None, list[dict]] = {}
    for r in pos:
        by.setdefault(issuer.get(r["securityId"]) or None, []).append(r)
    breaches, unknown = [], 0
    for iss, rs in by.items():
        bps = sum(int(r["marketValueMinor"]) for r in rs) * 10000 // total
        if iss is None:
            unknown += bps
        elif bps > p["limitBps"]:
            breaches.append({"groupId": iss, "bps": bps, "positionIds": sorted(r["id"] for r in rs)})
    return {"visible": True, "snapshotId": sid, "breaches": sorted(breaches, key=lambda b: b["groupId"]),
            "unknownBps": unknown}


def s05_compare(cases: dict) -> dict:
    """README: 'Compare hidden limit breaches'. A breach in the truth (by ultimate group) the method does not report."""
    def missed(which: str) -> int:
        n = 0
        for c in cases.values():
            got = {b["groupId"] for b in c[which].get("breaches", [])}
            n += sum(1 for b in c["truth"].get("breaches", []) if b["groupId"] not in got)
        return n
    return {"graph": missed("graph"), "baseline": missed("baseline")}


BUNDLE = Bundle("core")
COMPARATORS = {
    "S01": Comparator(
        "S01", graph=s01_graph, baseline=s01_baseline, compare=_captured, required=[],
        note="Architecture A's tiny data (demo42, read only): P7's payer A1 reaches confirmed case K1 through device D9 and "
             "A2, known before the transfer; the public terminal is excluded before expansion. Velocity (Flink), the "
             "shadow alert queue and alert volume at scale are not in the tiny data; one alert per case on both sides.",
        method={"graph": "account_prior_cases + account_device_network: two-hop device links to cases known at asOf, "
                         "hubs excluded, behind the persona and tenant gate",
                "baseline": "current rules: the payer's own confirmed cases known at asOf (no velocity data)"}),
    "S02": Comparator(
        "S02", graph=s02_graph, baseline=s02_baseline, compare=s02_compare, required=[],
        note="Architecture B's tiny data (demo42, read only): CO's ultimate owner AT (48% through BR, verified control on "
             "both hops, documents F1 and F2) is missed by a one-level register lookup. The tiny data has no cycles "
             "and no overlapping stakes; minutes per file and the jurisdiction rules are not measured.",
        method={"graph": "ownership_paths: dated, bounded (6 hops) assertion paths with path-level stakes, cycles and "
                         "source documents, approved definition cf-control@1",
                "baseline": "signed KYC file: direct holders from the shareholder register at asOf, one level"}),
    "S04": Comparator(
        "S04", graph=s04_graph, baseline=s04_baseline, compare=s04_compare, required=[],
        note="Architecture F's lineage (demo42, read only): a change to prices_eod reaches reports R1 and R2 through "
             "valuation_daily and positions_valued; the catalog's direct feeds list none. Code versions (Git, "
             "Jenkins), Airflow runs and hours to a signed impact assessment are not in the tiny data.",
        method={"graph": "lineage_downstream + reports_downstream: dated multi-hop lineage to reports and owners",
                "baseline": "catalog search: reports the dataset feeds directly, current lineage only"}),
    "S05": Comparator(
        "S05", graph=s05_graph, baseline=s05_baseline, compare=s05_compare, required=[],
        note="Architecture C's tiny data (demo42, read only): FUND1 looks within a 40% issuer limit for Atlas (20% direct) "
             "until Coral Components (30%) is rolled up to Atlas through verified control: 50%. The tiny data has "
             "no ETFs or SPVs and no duplicated direct positions; look-through stops at issuer parents.",
        method={"graph": "exposure_snapshot + group_exposure: pinned snapshot, one verified ultimate group per "
                         "position (cf-control@1), unknown coverage explicit",
                "baseline": "holdings engine: latest snapshot at asOf aggregated by direct issuer"}),
}
