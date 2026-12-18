"""Architecture F valuation delta: what a price correction changes, computed outside Neo4j.

For a price whose newest version supersedes an earlier one, the incorrect version is the superseded one and the window
in which it was live runs from its observation to the correction's. The job reads, through canonical tools, both
versions and the holdings of the security in the newest snapshot published while the bad price was live, then
computes in integers:

  portfolio delta (minor units) = units x (bad price - corrected price) x 10^exponent / 10^priceScale
  client delta                  = portfolio delta x shareBps / 10000

each rounded half-even to a whole minor unit (ISO 4217 exponent). Prices in different scales are brought to the larger
scale first; prices in different currencies are refused (no FX rate is part of the incident). The figures are recorded
through valuation_deltas_upsert, so the graph can trace where they land, and written to
evidence/runs/<run>/f-valuation-<price>.json.

Usage: python -m jobs.f_impact.valuation --run demo42 --price PX7
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

from graph.connection import assert_run_id, driver
from graph.tools import run_tool

ROOT = Path(__file__).resolve().parents[2]
EXPONENT = {"USD": 2, "EUR": 2, "GBP": 2, "CHF": 2, "JPY": 0}
METHOD = "jobs/f_impact/valuation v1: units x price difference, half-even to minor units; client share half-even"
FAR = "9999-12-31T23:59:59Z"


class ValuationError(ValueError):
    pass


def _round(x: Decimal) -> int:
    return int(x.quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def incident(versions: list[dict]) -> tuple[dict, dict]:
    """(bad, good): the newest version and the version it supersedes."""
    if not versions:
        raise ValuationError("no versions of this price")
    good = versions[-1]
    if good.get("supersedesVersion") is None:
        raise ValuationError(f"price {good['priceId']} v{good['version']} supersedes nothing: no correction")
    bad = next((v for v in versions if v["version"] == good["supersedesVersion"]), None)
    if bad is None:
        raise ValuationError(f"superseded version {good['supersedesVersion']} is not visible")
    return bad, good


def price_difference(bad: dict, good: dict) -> tuple[int, int]:
    """(difference, scale): bad minus good as an integer at the larger of the two scales."""
    if bad["currency"] != good["currency"]:
        raise ValuationError(f"currencies differ ({bad['currency']} vs {good['currency']}); no FX rate is in scope")
    scale = max(bad["priceScale"], good["priceScale"])
    b = bad["priceMinor"] * 10 ** (scale - bad["priceScale"])
    g = good["priceMinor"] * 10 ** (scale - good["priceScale"])
    return b - g, scale


def compute(versions: list[dict], positions: list[dict]) -> dict:
    """Pure: versions (price_versions rows) and positions (security_positions rows) -> the deltas."""
    bad, good = incident(versions)
    diff, scale = price_difference(bad, good)
    cur = bad["currency"]
    if cur not in EXPONENT:
        raise ValuationError(f"no minor-unit exponent for {cur}")
    exp = EXPONENT[cur]
    portfolios, clients = [], []
    for p in positions:
        if p["currency"] != cur:
            raise ValuationError(f"position {p['positionId']} is in {p['currency']}, price in {cur}")
        d = _round(Decimal(p["units"]) * Decimal(diff) * Decimal(10) ** exp / Decimal(10) ** scale)
        portfolios.append({"portfolioId": p["portfolioId"], "positionId": p["positionId"], "units": p["units"],
                           "deltaMinor": d, "sourceCatalog": p.get("sourceCatalog")})
        shares = sum(c["shareBps"] for c in p["clients"])
        if shares > 10000:
            raise ValuationError(f"{p['portfolioId']} backs {shares} bps of client accounts, above 10000")
        for c in sorted(p["clients"], key=lambda c: c["clientAccountId"]):
            clients.append({"clientAccountId": c["clientAccountId"], "portfolioId": p["portfolioId"],
                            "shareBps": c["shareBps"],
                            "deltaMinor": _round(Decimal(d) * Decimal(c["shareBps"]) / Decimal(10000))})
    snaps = {p["snapshotId"] for p in positions}
    if len(snaps) > 1:
        raise ValuationError(f"positions from more than one snapshot: {sorted(snaps)}")
    return {"priceId": bad["priceId"], "incidentId": f"{bad['priceId']}:v{bad['version']}-v{good['version']}",
            "securityId": bad["securityId"], "currency": cur,
            "bad": {k: bad[k] for k in ("version", "priceMinor", "priceScale", "observedAt")},
            "good": {k: good[k] for k in ("version", "priceMinor", "priceScale", "observedAt")},
            "window": {"from": bad["observedAt"], "to": good["observedAt"]},
            "datasetId": bad["datasetId"], "snapshotId": next(iter(snaps), None),
            "priceDifference": {"minor": diff, "scale": scale},
            "overstatementMinor": sum(p["deltaMinor"] for p in portfolios),
            "portfolios": portfolios, "clientAccounts": clients, "method": METHOD}


def run(run_id: str, tenant: str, price_id: str, write: bool = True) -> dict:
    assert_run_id(run_id)
    drv, db = driver(write=True)
    with drv, drv.session(database=db) as s:
        versions = run_tool(s, "price_versions", tenant=tenant, priceId=price_id, asOf=FAR)
        bad, _ = incident(versions)
        positions = run_tool(s, "security_positions", tenant=tenant, securityId=bad["securityId"],
                             asOf=bad["observedAt"])
        out = compute(versions, positions)
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = ([("Portfolio", p["portfolioId"], p["portfolioId"], p["units"], 0, p["deltaMinor"])
                 for p in out["portfolios"]]
                + [("ClientAccount", c["clientAccountId"], c["portfolioId"], 0, c["shareBps"], c["deltaMinor"])
                   for c in out["clientAccounts"]])
        rec = run_tool(s, "valuation_deltas_upsert", tenant=tenant, run=run_id, incidentId=out["incidentId"],
                       priceId=price_id, badVersion=out["bad"]["version"], goodVersion=out["good"]["version"],
                       securityId=out["securityId"], snapshotId=out["snapshotId"] or "", currency=out["currency"],
                       computedAt=now, knownAt=out["good"]["observedAt"], method=METHOD,
                       targetTypes=[r[0] for r in rows],
                       targetIds=[r[1] for r in rows], portfolioIds=[r[2] for r in rows],
                       units=[r[3] for r in rows], shareBps=[r[4] for r in rows], deltas=[r[5] for r in rows])[0]
    out |= {"run": run_id, "tenant": tenant, "computedAt": now, "recorded": rec}
    if rec["written"] != len(rows) or rec["landed"] != len(rows):
        raise ValuationError(f"recorded {rec} for {len(rows)} deltas")
    if write:
        p = ROOT / "evidence/runs" / run_id / f"f-valuation-{price_id}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, indent=2) + "\n")
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--tenant", default="N")
    ap.add_argument("--price", default="PX7")
    a = ap.parse_args(argv)
    print(json.dumps(run(a.run, a.tenant, a.price), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
