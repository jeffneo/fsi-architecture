"""The T51 valuation-input CSV and the QuantLib pricer that fills its npvMinor column.

CSV (one row per run, trade and quote the trade's valuation reads):
  run,trade,book,model,curve,baseCurve,quote,tenorYears,rate,valuationDate,notionalMinor,couponRate,maturityYears,
  npvMinor
- a zero curve is the set of (tenorYears, rate) quotes rows give it; a spread curve has one quote with an empty
  tenor (the spread) and names its baseCurve. Curves are built from every row of the run, so a trade's own rows may
  list fewer quotes than its valuation really reads (that is what a full revaluation detects).
- the trade is a fixed-rate bullet bond: notionalMinor (minor units), annual couponRate, maturityYears from the
  valuation date; model empty means the dependency export does not know how the trade is priced.
- npvMinor is the pricing library's result, in minor units (the T51 adapter reads it; price() computes it).
- a trade's first row is on the curve it is valued on (its own curve, before any base-curve rows).

The pricer: QuantLib ZeroCurve (linear in zero rates, continuous compounding, Actual/365 Fixed) with a node at the
valuation date equal to the first tenor's rate; spread curves are ZeroSpreadedTermStructure over their base; bonds
are FixedRateBond (annual, 30/360 bond basis, no calendar, settlement days 0) on DiscountingBondEngine.
"""

from __future__ import annotations

import csv
import io

COLUMNS = ["run", "trade", "book", "model", "curve", "baseCurve", "quote", "tenorYears", "rate", "valuationDate",
           "notionalMinor", "couponRate", "maturityYears", "npvMinor"]


def read(text: str) -> list[dict]:
    rows = list(csv.DictReader(io.StringIO(text)))
    if rows and list(rows[0]) != COLUMNS:
        raise ValueError(f"columns {list(rows[0])} != {COLUMNS}")
    return rows


def write(rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def curves_of(rows: list[dict]) -> dict[str, dict]:
    """curve → {"base": base or None, "points": {tenor: rate}, "spread": rate or None, "quotes": {quote: tenor}}."""
    out: dict[str, dict] = {}
    for r in rows:
        c = out.setdefault(r["curve"], {"base": r["baseCurve"] or None, "points": {}, "spread": None, "quotes": {}})
        if r["tenorYears"]:
            c["points"][int(r["tenorYears"])] = float(r["rate"])
        else:
            c["spread"] = float(r["rate"])
        c["quotes"][r["quote"]] = int(r["tenorYears"]) if r["tenorYears"] else None
    return out


def price(rows: list[dict], overrides: dict[str, float] | None = None, trades: set[str] | None = None) -> dict:
    """QuantLib NPVs (minor units) of the run's trades (or a subset), with quote rates optionally overridden."""
    import QuantLib as ql

    overrides = overrides or {}
    rows = [{**r, "rate": str(overrides[r["quote"]])} if r["quote"] in overrides else r for r in rows]
    vd = rows[0]["valuationDate"]
    today = ql.Date(int(vd[8:10]), int(vd[5:7]), int(vd[:4]))
    ql.Settings.instance().evaluationDate = today
    defs = curves_of(rows)
    built: dict[str, ql.YieldTermStructureHandle] = {}

    def curve(name: str):
        if name in built:
            return built[name]
        d = defs[name]
        if d["base"]:
            h = ql.YieldTermStructureHandle(ql.ZeroSpreadedTermStructure(
                curve(d["base"]), ql.QuoteHandle(ql.SimpleQuote(d["spread"]))))
        else:
            tenors = sorted(d["points"])
            dates = [today] + [today + ql.Period(t, ql.Years) for t in tenors]
            rates = [d["points"][tenors[0]]] + [d["points"][t] for t in tenors]
            h = ql.YieldTermStructureHandle(ql.ZeroCurve(dates, rates, ql.Actual365Fixed()))
        built[name] = h
        return h

    out = {}
    for r in rows:
        t = r["trade"]
        if t in out or (trades is not None and t not in trades):
            continue
        sched = ql.Schedule(today, today + ql.Period(int(r["maturityYears"]), ql.Years), ql.Period(ql.Annual),
                            ql.NullCalendar(), ql.Unadjusted, ql.Unadjusted, ql.DateGeneration.Backward, False)
        bond = ql.FixedRateBond(0, float(r["notionalMinor"]), sched, [float(r["couponRate"])],
                                ql.Thirty360(ql.Thirty360.BondBasis))
        bond.setPricingEngine(ql.DiscountingBondEngine(curve(r["curve"])))
        out[t] = round(bond.NPV())
    return out


def trade_curve(rows: list[dict]) -> dict[str, str]:
    """The curve each trade is valued on: the curve of its first row."""
    out: dict[str, str] = {}
    for r in rows:
        out.setdefault(r["trade"], r["curve"])
    return out


def version() -> str:
    import QuantLib as ql
    return ql.__version__
