"""Architecture C answer shaping over the ontology tools exposure_snapshot and position_group_assignments.

The gateway mirrors this in Java (Exposure.java) and the Spark job (jobs/c_exposure) computes the same numbers with
Spark decimals; golden tests hold all three to the same answer.

Rules (README architecture C):
- One approved group per position. Alternate control paths to the same group count the position once.
- Conflicting groups go to review. Unresolved positions (conflict, circular, truncated, missing issuer) keep their value
  in the denominator and are reported as unknown weight: missing evidence is never zero risk.
- Group exposure assigns the full value of controlled issuers. A pro rata ownership calculation is a different measure.
- Disputed: value whose issuer reaches another group only through a hop that withdrew verified control.
- Money stays in integer minor units; basis points are rounded half up; a limit breach compares exact values.
  Currencies are never mixed without a dated FX rate: a portfolio with more than one currency is refused.
"""

from __future__ import annotations

from graph.tools import run_tool
from services import definitions

LIMIT_BPS = 4000  # synthetic concentration limit (README: 40%)
MAX_POSITIONS = 1000
UNRESOLVED = ("conflict", "circular", "truncated", "missing-issuer")


class ExposureError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def bps(value: int, total: int) -> int:
    """Half-up basis points of value in total."""
    return 0 if total == 0 else (2 * value * 10000 + total) // (2 * total)


def breached(value: int, total: int, limit_bps: int) -> bool:
    return total > 0 and value * 10000 > limit_bps * total


def shape(snap: dict, rows: list[dict], as_of: str, portfolio_id: str, limit_bps: int = LIMIT_BPS,
          parents: dict[str, str] | None = None, definition: dict | None = None) -> dict:
    """Pure function of the tool rows (and, optionally, the hierarchy-join parent table)."""
    currencies = sorted({r["currency"] for r in rows})
    if len(currencies) > 1:
        raise ExposureError("mixed_currency", f"positions in {currencies}: no dated FX rate is applied here")
    total = sum(r["valueMinor"] for r in rows)

    def entry(key: str, ident, value: int, **extra) -> dict:
        return {key: ident, "valueMinor": value, "bps": bps(value, total),
                "breached": breached(value, total, limit_bps), **extra}

    direct: dict = {}
    for r in rows:
        direct[r["issuerId"]] = direct.get(r["issuerId"], 0) + r["valueMinor"]
    groups: dict[str, dict] = {}
    disputed: dict[str, dict] = {}
    unknown, review = [], []
    for r in rows:
        if r["status"] in UNRESOLVED:
            unknown.append({"positionId": r["positionId"], "status": r["status"], "valueMinor": r["valueMinor"],
                            "candidateGroupIds": r["candidateGroupIds"]})
            if r["status"] == "conflict":
                review.append({"positionId": r["positionId"], "issuerId": r["issuerId"],
                               "candidateGroupIds": sorted(r["candidateGroupIds"]), "reason": "conflicting groups"})
        else:
            g = groups.setdefault(r["groupId"], {"valueMinor": 0, "members": set(), "positionIds": []})
            g["valueMinor"] += r["valueMinor"]
            g["positionIds"].append(r["positionId"])
            g["members"].update(p for path in r["groupPaths"] for p in path)
        if r["disputedGroupId"] is not None:
            d = disputed.setdefault(r["disputedGroupId"], {"valueMinor": 0, "positionIds": [], "hopIds": set()})
            d["valueMinor"] += r["valueMinor"]
            d["positionIds"].append(r["positionId"])
            d["hopIds"].update(h for hops in r["disputedHopIds"] for h in hops)
    unknown_minor = sum(u["valueMinor"] for u in unknown)
    assigned = sum(g["valueMinor"] for g in groups.values())

    def ordered(d: dict) -> list:
        return sorted(d.items(), key=lambda kv: (-kv[1]["valueMinor"] if isinstance(kv[1], dict) else -kv[1],
                                                 kv[0] is None, kv[0] or ""))

    out = {
        "portfolioId": portfolio_id,
        "asOf": as_of,
        "snapshot": snap,
        "definition": definitions.stated(definition) if definition else None,
        "stale": snap["stale"],
        "currency": currencies[0] if currencies else None,
        "totalMinor": total,
        "limitBps": limit_bps,
        "direct": [entry("issuerId", k, v) for k, v in ordered(direct)],
        "groups": [entry("groupId", k, g["valueMinor"], members=sorted(g["members"]),
                         positionIds=sorted(g["positionIds"])) for k, g in ordered(groups)],
        "disputed": [entry("groupId", k, d["valueMinor"], positionIds=sorted(d["positionIds"]),
                           hopIds=sorted(d["hopIds"])) for k, d in ordered(disputed)],
        "unknown": {"valueMinor": unknown_minor, "bps": bps(unknown_minor, total), "positions": unknown},
        "review": review,
        "breaches": sorted(k for k, g in groups.items() if breached(g["valueMinor"], total, limit_bps)),
        "positions": [{k: r[k] for k in ("positionId", "securityId", "issuerId", "valueMinor", "currency", "status",
                                         "groupId", "groupPaths", "groupHopIds", "disputedGroupId", "disputedHopIds",
                                         "evidenceIds")} for r in rows],
        "reconciliation": {"positions": len(rows), "positionsMinor": total, "assignedMinor": assigned,
                           "unknownMinor": unknown_minor, "balanced": assigned + unknown_minor == total},
        "evidenceIds": sorted({f"doc:{e}" for r in rows for e in r["evidenceIds"]}),
    }
    if parents is not None:
        hj: dict = {}
        for r in rows:
            key = None if r["issuerId"] is None else parents.get(r["issuerId"], r["issuerId"])
            hj[key] = hj.get(key, 0) + r["valueMinor"]
        out["hierarchyJoin"] = [entry("groupId", k, v) for k, v in ordered(hj)]
    return out


def exposure(session, tenant: str, portfolio_id: str, as_of: str, snapshot_id: str = "",
             limit_bps: int = LIMIT_BPS, parents: dict[str, str] | None = None,
             definition: str | None = None) -> dict:
    d = definitions.resolve(session, tenant, as_of, definition)
    snap = run_tool(session, "exposure_snapshot", tenant=tenant, portfolioId=portfolio_id, asOf=as_of,
                    snapshotId=snapshot_id)[0]
    if snap["snapshotId"] is None:
        what = f"snapshot {snapshot_id}" if snapshot_id else "no valued holdings snapshot"
        raise ExposureError("no_snapshot", f"{what} published by {as_of} for {portfolio_id}")
    rows = run_tool(session, "position_group_assignments", tenant=tenant, portfolioId=portfolio_id,
                    snapshotId=snap["snapshotId"], asOf=as_of, definitionId=d["definitionId"],
                    limit=MAX_POSITIONS + 1)
    if len(rows) > MAX_POSITIONS:
        raise ExposureError("too_many_positions", f"more than {MAX_POSITIONS} positions; use the Spark job")
    return shape(snap, rows, as_of, portfolio_id, limit_bps, parents, d)
