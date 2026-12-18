"""T51 QuantLib: valuation inputs and NPVs → quote, curve, model, trade and book dependencies (README T51).

Source: the valuation-input CSV (adapters/T51_quantlib/valuation.py): trade, curve, quote, valuationDate and the
NPV QuantLib produced, one row per run, trade and quote, plus the book, model, base curve and bond terms.
Normalized: one record per row: run, trade, book, model, curve, baseCurve, quote, tenor, rate, valuation date, NPV.
Effect (trading bundle, from the first run): MarketQuote, YieldCurve, PricingModel, BookedTrade and TradingBook
nodes with CALIBRATED_FROM, BUILT_ON, USES_CURVE, PRICED_WITH and BOOKED_IN; a book holding a trade without a model
has dependencyCoverage "incomplete".

README acceptance: "Revalue a full sample to detect missed dependencies." The edge fixture holds a full-sample
revaluation (runs base and corrected, one quote changed). The adapter reports which trades' NPVs changed, which of
those the declared dependency graph (trade → model → curve → base curves → quote) does not reach (missed
dependencies: here the trade with no model), which a direct trade → quote listing would miss (the spread-curve trade
too), and candidates that did not change.

Live (library): QuantLib 1.44.1 in-process recomputes every NPV of the happy fixture from its inputs (npvMinor
blanked); the adapter reads QuantLib's CSV and must give expected/happy.json.
"""

from __future__ import annotations

from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel
from adapters.T51_quantlib.valuation import curves_of, price, read, trade_curve, version, write

HERE = Path(__file__).parent
RUN = "x-t51"
TENANT = "N"
OBSERVED = "2026-06-01T18:00:00Z"
IN_FORCE = "2026-05-01T00:00:00Z"


def dependency_effect(rows: list[dict], run: str, tenant: str = TENANT, source: str = "valuation-inputs",
                      observed: str = OBSERVED, in_force: str = IN_FORCE) -> Effect:
    """The dependency graph of one run's rows."""
    def env(sid):
        return {"source": source, "sourceId": sid, "version": 1, "observedAt": observed, "effectiveFrom": in_force,
                "run": run}

    def r(t, a, b, sid):
        return rel(t, a, b, {"tenant": tenant, "source": source, "sourceId": sid, "version": 1},
                   observedAt=observed, effectiveFrom=in_force, run=run)

    def k(i):
        return {"tenant": tenant, "id": i}

    def curr(c):
        parts = c.split("-")
        return parts[parts.index("CRV") + 1][:3] if "CRV" in parts[:-1] else parts[-1][:3]

    eff = Effect()
    defs = curves_of(rows)
    quotes = {}
    for x in rows:
        quotes[x["quote"]] = x
    for q, x in sorted(quotes.items()):
        props = {"ticker": q, "rate": float(x["rate"]), **env(q)}
        if x["tenorYears"]:
            props["tenorYears"] = int(x["tenorYears"])
        eff.nodes.append(node("MarketQuote", k(q), **props))
    for c, d in sorted(defs.items()):
        eff.nodes.append(node("YieldCurve", k(c), currency=curr(c), curveType="spread" if d["base"] else "zero",
                              **env(c)))
        for q in sorted(d["quotes"]):
            eff.rels.append(r("CALIBRATED_FROM", ("YieldCurve", k(c)), ("MarketQuote", k(q)), f"{c}>{q}"))
        if d["base"]:
            eff.rels.append(r("BUILT_ON", ("YieldCurve", k(c)), ("YieldCurve", k(d["base"])), f"{c}^{d['base']}"))
    tc = trade_curve(rows)
    trades, models, books = {}, {}, {}
    for x in rows:
        trades.setdefault(x["trade"], x)
        if x["model"]:
            models.setdefault(x["model"], tc[x["trade"]])
        books.setdefault(x["book"], set()).add(bool(x["model"]))
    for m, c in sorted(models.items()):
        eff.nodes.append(node("PricingModel", k(m), library="QuantLib", modelName="DiscountingBondEngine", **env(m)))
        eff.rels.append(r("USES_CURVE", ("PricingModel", k(m)), ("YieldCurve", k(c)), f"{m}>{c}"))
    for b, has in sorted(books.items()):
        eff.nodes.append(node("TradingBook", k(b), name=b, dependencyCoverage="complete" if all(has) else "incomplete",
                              **env(b)))
    for t, x in sorted(trades.items()):
        eff.nodes.append(node("BookedTrade", k(t), productType="fixed-rate-bond", notionalMinor=int(x["notionalMinor"]),
                              currency=curr(tc[t]), couponRate=float(x["couponRate"]),
                              maturityYears=int(x["maturityYears"]), **env(t)))
        eff.rels.append(r("BOOKED_IN", ("BookedTrade", k(t)), ("TradingBook", k(x["book"])), f"{t}>{x['book']}"))
        if x["model"]:
            eff.rels.append(r("PRICED_WITH", ("BookedTrade", k(t)), ("PricingModel", k(x["model"])),
                              f"{t}>{x['model']}"))
    eff.nodes.sort(key=lambda n: (n["label"], n["key"]["id"]))
    eff.rels.sort(key=lambda x: (x["type"], x["key"]["sourceId"]))
    return eff


def reachable_quotes(rows: list[dict]) -> dict[str, set[str]]:
    """trade → quotes the declared graph reaches: model → curve → base curves → quotes; empty without a model."""
    defs, tc = curves_of(rows), trade_curve(rows)
    out: dict[str, set[str]] = {}
    for x in rows:
        t = x["trade"]
        out.setdefault(t, set())
        if not x["model"]:
            continue
        c = tc[t]
        while c:
            out[t] |= set(defs[c]["quotes"])
            c = defs[c]["base"]
    return out


def exchange(raw: bytes, case: str) -> Exchange:
    rows = read(raw.decode())
    runs = list(dict.fromkeys(r["run"] for r in rows))
    by_run = {n: [r for r in rows if r["run"] == n] for n in runs}
    normalized = sorted(({"run": r["run"], "trade": r["trade"], "book": r["book"], "model": r["model"] or None,
                          "curve": r["curve"], "baseCurve": r["baseCurve"] or None, "quote": r["quote"],
                          "tenorYears": int(r["tenorYears"]) if r["tenorYears"] else None, "rate": float(r["rate"]),
                          "valuationDate": r["valuationDate"], "npvMinor": int(r["npvMinor"])} for r in rows),
                        key=lambda r: (r["run"], r["trade"], r["quote"]))
    npv = {n: {r["trade"]: int(r["npvMinor"]) for r in rs} for n, rs in by_run.items()}
    outcome = {"runs": runs, "trades": len(npv[runs[0]]), "npvMinor": npv}
    if len(runs) > 1:
        a, b = by_run[runs[0]], by_run[runs[-1]]
        ra = {r["quote"]: r["rate"] for r in a}
        corrected = sorted({r["quote"] for r in b if ra.get(r["quote"]) != r["rate"]})
        changed = sorted(t for t in npv[runs[0]] if npv[runs[-1]].get(t) != npv[runs[0]][t])
        reach = reachable_quotes(a)
        listed: dict[str, set[str]] = {}
        for r in a:
            listed.setdefault(r["trade"], set()).add(r["quote"])
        candidates = sorted(t for t, qs in reach.items() if qs & set(corrected))
        outcome.update({"correctedQuotes": corrected, "changed": changed, "candidates": candidates,
                        "missedDependencies": sorted(set(changed) - set(candidates)),
                        "directListingWouldMiss": sorted(t for t in changed if not listed[t] & set(corrected)),
                        "unchangedCandidates": sorted(set(candidates) - set(changed))})
    return Exchange(normalized=normalized, effect=dependency_effect(by_run[runs[0]], RUN), outcome=outcome)


def live_check(env) -> LiveResult:
    rows = read((HERE / "fixtures/happy.csv").read_text())
    inputs = [{**r, "npvMinor": ""} for r in rows]
    npv = price(inputs)
    out = write([{**r, "npvMinor": str(npv[r["trade"]])} for r in inputs])
    return LiveResult(version=version(), exchange=exchange(out.encode(), "happy"),
                      detail={"engine": "QuantLib FixedRateBond + DiscountingBondEngine on ZeroCurve",
                              "tradesPriced": len(npv)})


CONTRACT = Contract(
    id="T51",
    source_format="CSV valuation inputs and results: run,trade,book,model,curve,baseCurve,quote,tenorYears,rate,"
                  "valuationDate,notionalMinor,couponRate,maturityYears,npvMinor",
    ontology="trading",
    cases=[Case("happy", "fixtures/happy.csv",
                "Two EUR bonds valued on one zero curve calibrated from four quotes: the dependency graph quote → "
                "curve → model → trade → book, and the NPVs QuantLib produced (106,888,460 and 50,480,232 minor)."),
           Case("edge", "fixtures/edge.csv",
                "README acceptance: a full-sample revaluation after the 5Y quote is corrected (2.50% → 2.62%). Three "
                "of four trades change; the 3Y bond with no model is a missed dependency (the graph cannot reach it), "
                "the spread-curve bond is found only through BUILT_ON (a direct trade → quote listing misses it), "
                "and the 1Y bond is a candidate whose NPV did not change.")],
    exchange=exchange,
    live=Live(kind="library", version="1.44.1", check=live_check, compare="exact",
              note="QuantLib-Python 1.44.1 in-process (the project's extensions extra) reprices the happy inputs"),
    activation="Export the pricing service's valuation inputs (trade, curve, quotes, model) and NPVs in this CSV "
               "shape after each run; load the dependency graph with the trading bundle mappings.",
    upstream="QuantLib 1.44.1",
    license="BSD-3-Clause (QuantLib license)",
)
