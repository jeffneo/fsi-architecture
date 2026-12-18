"""Independent oracle: computes the README's expected answers from the fixture files with plain Python.

It reads seed/fixtures directly (never the generator output or Neo4j), so a mistake in the generator, the
loader or the hand-written answer keys cannot hide behind another component.
"""

from __future__ import annotations

import csv
import json
from datetime import datetime
from itertools import pairwise
from pathlib import Path

FIX = Path(__file__).resolve().parents[2] / "seed/fixtures"
DEFAULT_OBSERVED = "2026-01-01T00:00:00Z"
CURRENCY_MINOR_DIGITS = {"USD": 2}


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _csv(name):
    with (FIX / "tiny" / name).open(newline="") as f:
        return list(csv.DictReader(f))


def _json(rel):
    return json.loads((FIX / rel).read_text())


# ---------------- A / D ----------------
def device_paths(account: str, cutoff: str) -> dict:
    cut = ts(cutoff)
    nar = _json("tiny/narrative.json")
    obs = [o for o in _csv("device_observations.csv") if ts(o["seenAt"]) < cut]
    shared = {o["deviceId"] for o in _csv("device_observations.csv") if o["shared"] == "true"}
    cases = [c for c in nar["cases"] if ts(c["confirmedAt"]) < cut]
    mine = {o["deviceId"] for o in obs if o["accountId"] == account and o["deviceId"] not in shared}
    paths = []
    for o in obs:
        if o["deviceId"] in mine and o["accountId"] != account:
            for c in cases:
                if c["accountId"] == o["accountId"]:
                    paths.append({"account": account, "device": o["deviceId"], "linkedAccount": o["accountId"],
                                  "case": c["caseId"]})
    direct = sorted(c["caseId"] for c in cases if c["accountId"] == account)
    future = sorted(c["caseId"] for c in nar["cases"] if ts(c["confirmedAt"]) >= cut)
    paths.sort(key=lambda p: (p["linkedAccount"], p["device"], p["case"]))
    return {"directPriorCases": direct, "devicePaths": paths, "sharedDevices": sorted(shared), "futureCases": future,
            "uniquePriorConfirmedNeighbors": len({p["linkedAccount"] for p in paths})}


# ---------------- B / C / G ----------------
def ownership_as_of(cutoff: str, with_correction: bool) -> dict[tuple[str, str], dict]:
    cut = ts(cutoff)
    recs = []
    for o in _csv("ownership.csv"):
        recs.append({"owner": o["ownerId"], "owned": o["ownedId"], "version": 1, "stakeBps": int(o["stakeBps"]),
                     "verified": o["verifiedControl"] == "true", "docId": o["docId"] or None,
                     "observedAt": DEFAULT_OBSERVED})
    if with_correction:
        for r in _json("b-correction/ownership.json")["records"]:
            recs.append({"owner": r["ownerId"], "owned": r["ownedId"], "version": r["version"],
                         "stakeBps": r["stakeBps"], "verified": r["verifiedControl"], "docId": r["docId"],
                         "observedAt": r["observedAt"]})
    latest: dict[tuple[str, str], dict] = {}
    history: dict[tuple[str, str], list[dict]] = {}
    for r in sorted(recs, key=lambda r: r["version"]):
        if ts(r["observedAt"]) <= cut:
            key = (r["owner"], r["owned"])
            latest[key] = r
            history.setdefault(key, []).append(r)
    for key, r in latest.items():
        r["disputed"] = (not r["verified"]) and any(h["verified"] for h in history[key])
    return latest


def paths_from(root: str, links: dict, accept, max_hops: int = 6) -> list[list[str]]:
    """Maximal acyclic paths from root following links that satisfy accept(link)."""
    out = []

    def walk(path):
        nxt = [owned for (owner, owned), r in sorted(links.items()) if owner == path[-1] and accept(r)
               and owned not in path]
        if not nxt or len(path) > max_hops:
            if len(path) > 1:
                out.append(path)
            return
        for n in nxt:
            walk(path + [n])

    walk([root])
    return out


def indirect_interest(root: str, cutoff: str) -> list[dict]:
    links = ownership_as_of(cutoff, with_correction=False)
    res = []
    for p in paths_from(root, links, lambda r: True):
        bps = 10000
        for a, b in pairwise(p):
            bps = bps * links[(a, b)]["stakeBps"] // 10000
        res.append({"path": p, "stakeBps": bps})
    return res


def control_rule(version: str):
    v = {x["ontologyVersion"]: x for x in _json("g-ontology/versions.json")["versions"]}[version]
    if v["controlRule"] == "verified_control_each_hop":
        return lambda r: r["verified"]
    if v["controlRule"] == "stake_above_threshold_each_hop":
        return lambda r: r["stakeBps"] > v["thresholdBps"]
    raise ValueError(v["controlRule"])


def group(root: str, cutoff: str, with_correction: bool, rule) -> set[str]:
    links = ownership_as_of(cutoff, with_correction)
    members = {root}
    for p in paths_from(root, links, rule):
        members.update(p)
    return members


def control_view(root: str, cutoff: str, with_correction: bool) -> dict:
    links = ownership_as_of(cutoff, with_correction)
    return {"verifiedControlPaths": paths_from(root, links, lambda r: r["verified"]),
            "disputedLinks": [list(k) for k, r in sorted(links.items()) if r["disputed"]]}


def holdings(snapshot: str = "H1") -> list[dict]:
    return [h for h in _csv("holdings.csv") if h["snapshot"] == snapshot]


def exposure(root: str, cutoff: str, with_correction: bool, version: str = "1") -> dict:
    rows = holdings()
    total = sum(int(h["marketValueMinor"]) for h in rows)
    members = group(root, cutoff, with_correction, control_rule(version))
    disputed_members = group(root, cutoff, with_correction, lambda r: r["verified"] or r["disputed"]) - members
    direct = sum(int(h["marketValueMinor"]) for h in rows if h["issuer"] == root)
    grp = sum(int(h["marketValueMinor"]) for h in rows if h["issuer"] in members)
    disp = sum(int(h["marketValueMinor"]) for h in rows if h["issuer"] in disputed_members)
    return {"totalMinor": total, "directMinor": direct, "directBps": direct * 10000 // total,
            "groupIssuers": sorted(members), "groupMinor": grp, "groupBps": grp * 10000 // total,
            "disputedMinor": disp, "disputedBps": disp * 10000 // total,
            "groupRows": sorted(f"{h['snapshot']}:{h['portfolio']}:{h['security']}" for h in rows
                                if h["issuer"] in members)}


def citations(root: str, cutoff: str) -> list[dict]:
    links = ownership_as_of(cutoff, with_correction=False)
    pages = {json.loads(x)["docId"]: json.loads(x)["page"]
             for x in (FIX / "tiny/documents.jsonl").read_text().splitlines() if x.strip()}
    out = []
    for p in paths_from(root, links, lambda r: r["verified"]):
        for a, b in pairwise(p):
            d = links[(a, b)]["docId"]
            if d and {"docId": d, "page": pages[d]} not in out:
                out.append({"docId": d, "page": pages[d]})
    return out


# ---------------- F ----------------
def pricing_incident() -> dict:
    fx = _json("f-pricing/fixture.json")
    prices = sorted(fx["prices"], key=lambda p: p["version"])
    bad, good = prices[0], prices[-1]
    assert bad["priceScale"] == good["priceScale"]
    digits = CURRENCY_MINOR_DIGITS[bad["currency"]]
    per_unit = bad["priceMinor"] - good["priceMinor"]
    scale_down = 10 ** (bad["priceScale"] - digits)
    by_pf = {p["portfolio"]: p["units"] * per_unit // scale_down for p in fx["positions"]}
    by_ca = {c["clientAccountId"]: by_pf[c["portfolio"]] * c["shareBps"] // 10000 for c in fx["clientAccounts"]}
    pl = fx["pipelines"][0]
    reports = sorted(r["reportId"] for r in fx["reports"] if set(r["feeds"]) & set(pl["outputs"]))
    owners = {d["datasetId"]: d["ownerTeamId"] for d in fx["datasets"]}
    owners.update({r["reportId"]: r["ownerTeamId"] for r in fx["reports"]})

    window = (ts(bad["observedAt"]), ts(good["observedAt"]))
    tuples = fx["fgaTuples"]

    def grants(principal):
        """Intervals during which principal could view FUND2 (direct, or via team membership)."""
        out = []
        for t in tuples:
            # contracts/authz/openfga-model.json: viewer = adviser or delegate
            if t["objectType"] == "portfolio" and t["object"] == "FUND2" and t["relation"] in ("adviser", "delegate"):
                start, end = ts(t["writtenAt"]), ts(t["deletedAt"]) if t.get("deletedAt") else None
                if t["subject"] == principal and not t.get("subjectRelation"):
                    out.append((start, end))
                elif t.get("subjectRelation") == "member":
                    for m in tuples:
                        if (m["subject"] == principal and m["relation"] == "member" and m["object"] == t["subject"]):
                            ms = ts(m["writtenAt"])
                            me = ts(m["deletedAt"]) if m.get("deletedAt") else None
                            ends = [e for e in (end, me) if e]
                            out.append((max(start, ms), min(ends) if ends else None))
        return out

    users = sorted(p["principalId"] for p in fx["principals"] if p["principalType"] == "user")
    current, window_only, never = [], [], []
    for u in users:
        g = grants(u)
        if any(e is None for _, e in g):
            current.append(u)
        elif any(s < window[1] and (e is None or e > window[0]) for s, e in g):
            window_only.append(u)
        else:
            never.append(u)
    return {"overstatementMinor": sum(by_pf.values()), "byPortfolioMinor": by_pf, "byClientAccountMinor": by_ca,
            "lineage": [*pl["inputs"], pl["pipelineId"], *pl["outputs"]], "reports": reports, "owners": owners,
            "advisersCurrent": current, "advisersExposureWindowOnly": window_only, "advisersNever": never}
