"""T59 OpenGamma Strata: trade, curve and marketDataId sensitivities → quote, curve, model and trade dependencies
(README T59).

Source: the sensitivity CSV the Java adapter prints from Strata (live/src/main/java/cf/live/Main.java):
  run,trade,curve,marketDataId,rate,curveVersion,conventionVersion,pvMinor,sensitivityMinor
one row per run, trade and curve node: the node's zero rate, the version of the conventions the curve was calibrated
with and the version the trade was priced with, the trade's PV (minor units) and its PV01 to the node (minor units
per basis point; ImmutableRatesProvider.parameterSensitivity of DiscountingPaymentPricer point sensitivities).
Normalized: one record per row; a dependency is a non-zero sensitivity.
Effect (trading bundle, from the first run): MarketQuote per node, the YieldCurve, one Strata PricingModel per curve,
the BookedTrade nodes; CALIBRATED_FROM, USES_CURVE and PRICED_WITH.

README acceptance: "Version conventions and compare with complete recalculation." Every row carries both convention
versions; a row whose trade was priced with other conventions than the curve's is flagged, never merged into the
dependency set silently. With several runs (base = full run before a quote correction, full = complete recalculation
after it, targeted = the targeted rerun), the outcome lists trades whose PV changed in the complete recalculation but
were not rerun (missed), trades rerun without need, and targeted PVs that disagree with the complete run.

Live (library): the Java program (live/pom.xml, strata-pricer 2.12.78 from Maven Central) prices the happy inputs
(live/inputs.csv: curve nodes and trades) and prints the CSV; the adapter must give expected/happy.json from it.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel
from adapters.T57_quickfixj.contract import mvn

HERE = Path(__file__).parent
RUN = "x-t59"
TENANT = "N"
OBSERVED = "2026-06-01T18:00:00Z"
IN_FORCE = "2026-05-01T00:00:00Z"
COLUMNS = ["run", "trade", "curve", "marketDataId", "rate", "curveVersion", "conventionVersion", "pvMinor",
           "sensitivityMinor"]


def read(text: str) -> list[dict]:
    rows = list(csv.DictReader(io.StringIO(text)))
    if rows and list(rows[0]) != COLUMNS:
        raise ValueError(f"columns {list(rows[0])} != {COLUMNS}")
    return rows


def effect(rows: list[dict]) -> Effect:
    def env(sid):
        return {"source": "strata", "sourceId": sid, "version": 1, "observedAt": OBSERVED, "effectiveFrom": IN_FORCE,
                "run": RUN}

    def k(i):
        return {"tenant": TENANT, "id": i}

    def r(t, a, b, sid):
        return rel(t, a, b, {"tenant": TENANT, "source": "strata", "sourceId": sid, "version": 1},
                   observedAt=OBSERVED, effectiveFrom=IN_FORCE, run=RUN)

    eff = Effect()
    quotes = {x["marketDataId"]: x for x in rows}
    curves = sorted({x["curve"] for x in rows})
    for q, x in sorted(quotes.items()):
        eff.nodes.append(node("MarketQuote", k(q), ticker=q, rate=float(x["rate"]),
                              tenorYears=int(q.rsplit("-", 1)[1].rstrip("Y")), **env(q)))
    for c in curves:
        model = f"T59-MOD-{c.split('-', 1)[1]}"
        eff.nodes.append(node("YieldCurve", k(c), currency=c.split("-")[1], curveType="zero", **env(c)))
        eff.nodes.append(node("PricingModel", k(model), library="OpenGamma Strata",
                              modelName="DiscountingPaymentPricer", **env(model)))
        eff.rels.append(r("USES_CURVE", ("PricingModel", k(model)), ("YieldCurve", k(c)), f"{model}>{c}"))
        for q in sorted({x["marketDataId"] for x in rows if x["curve"] == c}):
            eff.rels.append(r("CALIBRATED_FROM", ("YieldCurve", k(c)), ("MarketQuote", k(q)), f"{c}>{q}"))
    trades = {}
    for x in rows:
        trades.setdefault(x["trade"], x["curve"])
    for t, c in sorted(trades.items()):
        model = f"T59-MOD-{c.split('-', 1)[1]}"
        eff.nodes.append(node("BookedTrade", k(t), productType="fixed-cashflows", currency=c.split("-")[1], **env(t)))
        eff.rels.append(r("PRICED_WITH", ("BookedTrade", k(t)), ("PricingModel", k(model)), f"{t}>{model}"))
    eff.nodes.sort(key=lambda n: (n["label"], n["key"]["id"]))
    eff.rels.sort(key=lambda x: (x["type"], x["key"]["sourceId"]))
    return eff


def exchange(raw: bytes, case: str) -> Exchange:
    rows = read(raw.decode())
    runs = list(dict.fromkeys(x["run"] for x in rows))
    normalized = sorted(({"run": x["run"], "trade": x["trade"], "curve": x["curve"], "marketDataId": x["marketDataId"],
                          "curveVersion": x["curveVersion"], "conventionVersion": x["conventionVersion"],
                          "pvMinor": int(x["pvMinor"]), "sensitivityMinor": int(x["sensitivityMinor"]),
                          "dependency": int(x["sensitivityMinor"]) != 0} for x in rows),
                        key=lambda x: (x["run"], x["trade"], x["marketDataId"]))
    by_run = {n: [x for x in normalized if x["run"] == n] for n in runs}
    first = by_run[runs[0]]
    deps: dict[str, list[str]] = {}
    for x in first:
        deps.setdefault(x["trade"], [])
        if x["dependency"]:
            deps[x["trade"]].append(x["marketDataId"])
    outcome = {"runs": runs, "dependencies": {t: sorted(v) for t, v in sorted(deps.items())},
               "zeroSensitivityRows": sum(not x["dependency"] for x in normalized),
               "conventionMismatches": [
                   {"run": r, "trade": t, "curve": c, "curveVersion": cv, "conventionVersion": tv}
                   for r, t, c, cv, tv in sorted({(x["run"], x["trade"], x["curve"], x["curveVersion"],
                                                   x["conventionVersion"]) for x in normalized
                                                  if x["curveVersion"] != x["conventionVersion"]})],
               "pvMinor": {n: {x["trade"]: x["pvMinor"] for x in rs} for n, rs in by_run.items()}}
    if {"base", "full", "targeted"} <= set(runs):
        pv = outcome["pvMinor"]
        changed = sorted(t for t in pv["full"] if pv["full"][t] != pv["base"].get(t))
        rerun = sorted(pv["targeted"])
        outcome.update({"changedInFull": changed, "targeted": rerun,
                        "missedByTargeted": sorted(set(changed) - set(rerun)),
                        "rerunWithoutChange": sorted(set(rerun) - set(changed)),
                        "targetedPvDisagrees": sorted(t for t in rerun if pv["targeted"][t] != pv["full"].get(t))})
    return Exchange(normalized=normalized, effect=effect([x for x in rows if x["run"] == runs[0]]), outcome=outcome)


def live_check(env) -> LiveResult:
    out = mvn(HERE / "live", "compile", "exec:exec", f"-Din={HERE / 'live/inputs.csv'}")
    lines = out.splitlines()
    version = next((x.split()[1] for x in lines if x.startswith("VERSION ")), "unknown")
    csv_text = "\n".join(x for x in lines if not x.startswith("VERSION ")) + "\n"
    return LiveResult(version=version, exchange=exchange(csv_text.encode(), "happy"),
                      detail={"engine": "Strata DiscountingPaymentPricer on InterpolatedNodalCurve (zero rates, "
                                        "linear, ACT/365F)", "rows": len(lines) - 2})


CONTRACT = Contract(
    id="T59",
    source_format="Sensitivity CSV printed by the Java Strata adapter: run,trade,curve,marketDataId,rate,"
                  "curveVersion,conventionVersion,pvMinor,sensitivityMinor",
    ontology="trading",
    cases=[Case("happy", "fixtures/happy.csv",
                "Strata's output for two EUR trades on one four-node zero curve: a 5Y 4% bullet (PV 106,887,614 "
                "minor, PV01 -47,233 to the 5Y node) depends on all four nodes; a 1Y zero-coupon payment (PV "
                "49,009,934 = 50,000,000 x e^-0.02, PV01 -4,901) depends on the 1Y node only, its other three rows "
                "are zero and are not dependencies."),
           Case("edge", "fixtures/edge.csv",
                "README acceptance: runs base (full, before the 5Y quote is corrected 2.50% → 2.62%), full (complete "
                "recalculation after it) and targeted (the rerun). T59-T3 changed in the complete recalculation but "
                "was not rerun (missed); T59-T2 was rerun without need; T59-T1 was rerun with conventions v2 while "
                "the curve is calibrated with v3, which is flagged. All PVs and sensitivities are Strata's output; "
                "the targeted run is assembled from it (its v2 label is the fixture's).")],
    exchange=exchange,
    live=Live(kind="library", version="2.12.78", check=live_check, compare="exact",
              note="strata-pricer 2.12.78 (Maven Central), Java 21: DiscountingPaymentPricer and "
                   "ImmutableRatesProvider.parameterSensitivity on an InterpolatedNodalCurve"),
    activation="Run the Java adapter inside the valuation service after calibration: for each trade print PV and "
               "market-quote sensitivities with the curve and convention versions; load the dependencies with the "
               "trading bundle mappings and request targeted reruns from them.",
    upstream="OpenGamma Strata 2.12.78",
    license="Apache-2.0",
)
