"""T52 Open Source Risk Engine (ORE): portfolio and netting XML plus exposure CSVs → netting sets, counterparties and
exposure runs (README T52).

Source: an ORE run directory as one text file: each file is introduced by a line "==> <path> <==" (the format
`head` prints for several files). portfolio.xml (ORE Portfolio: Trade/TradeType/Envelope with CounterParty and
NettingSetId) and netting.xml (ORE NettingSetDefinitions: NettingSetId, ActiveCSAFlag, CSADetails) are the run
inputs; <runId>/exposure_nettingset_<id>.csv files are ORE's exposure output (#NettingSet,Time,Date,EPE,ENE,PFE,...),
the directory name being the run ID. Amounts are in the run's base currency (EUR here).
Normalized: one record per exposure file (the README's nettingSet,EPE): run ID, netting set, peak EPE in minor units,
as-of date, whether netting.xml defines the netting set, its CSA flag and the trades ORE assigns to it.
Effect (trading bundle): NettingSet, Party (counterparty), BookedTrade and ExposureRun nodes; IN_NETTING_SET,
WITH_COUNTERPARTY and EXPOSURE_IN (peak EPE per run).

README acceptance: "Preserve legally reviewed netting boundaries and run IDs." netting.xml is the legally reviewed
boundary: a netting set it defines is legallyReviewed; an exposure for a netting set it does not define is kept but
marked not reviewed; a trade without a NettingSetId stands alone and is never netted with the counterparty's other
trades; two netting sets of one counterparty stay two; each run's exposure is a separate EXPOSURE_IN keyed by run ID.

Live: ORE 1.8.18.0 (the official open-source-risk-engine Python wheel, in a python:3.12 container) parses the happy
portfolio.xml and netting.xml with ORE's own Portfolio and NettingSetManager; the adapter runs on what ORE reads back
(trade IDs, types, counterparties, netting set IDs, CSA flags) with the run's exposure files and must give
expected/happy.json. ORE does not simulate here: the exposure CSVs are the fixture's.
"""

from __future__ import annotations

import csv
import io
import json
import xml.etree.ElementTree as ET
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t52"
TENANT = "N"
CCY = "EUR"


def split_files(raw: bytes) -> dict[str, str]:
    files, cur, buf = {}, None, []
    for line in raw.decode().splitlines(keepends=True):
        if line.startswith("==> ") and line.rstrip().endswith(" <=="):
            if cur:
                files[cur] = "".join(buf)
            cur, buf = line.strip()[4:-4], []
        else:
            buf.append(line)
    if cur:
        files[cur] = "".join(buf)
    return files


def read_portfolio(xml: str) -> list[dict]:
    out = []
    for t in ET.fromstring(xml).iter("Trade"):
        env = t.find("Envelope")
        out.append({"id": t.get("id"), "tradeType": t.findtext("TradeType"),
                    "counterparty": env.findtext("CounterParty"), "nettingSetId": env.findtext("NettingSetId") or ""})
    return out


def read_netting(xml: str) -> list[dict]:
    return [{"id": n.findtext("NettingSetId"), "activeCsa": (n.findtext("ActiveCSAFlag") or "").lower() == "true"}
            for n in ET.fromstring(xml).iter("NettingSet")]


def read_exposures(files: dict[str, str]) -> list[dict]:
    out = []
    for path, text in sorted(files.items()):
        name = path.rsplit("/", 1)[-1]
        if not name.startswith("exposure_nettingset_") or "/" not in path:
            continue
        rows = list(csv.DictReader(io.StringIO(text.replace("#NettingSet", "NettingSet", 1))))
        out.append({"runId": path.rsplit("/", 1)[0], "nettingSetId": rows[0]["NettingSet"],
                    "asOfDate": min(r["Date"] for r in rows),
                    "peakEpeMinor": max(round(float(r["EPE"]) * 100) for r in rows)})
    return out


def build(trades: list[dict], sets: list[dict], exposures: list[dict]) -> Exchange:
    defined = {s["id"]: s for s in sets}
    by_ns: dict[str, list[dict]] = {}
    standalone = []
    for t in trades:
        if t["nettingSetId"]:
            by_ns.setdefault(t["nettingSetId"], []).append(t)
        else:
            standalone.append(t["id"])
    normalized = sorted(({"runId": e["runId"], "nettingSetId": e["nettingSetId"], "asOfDate": e["asOfDate"],
                          "peakEpeMinor": e["peakEpeMinor"], "currency": CCY,
                          "legallyReviewed": e["nettingSetId"] in defined,
                          "activeCsa": defined.get(e["nettingSetId"], {}).get("activeCsa", False),
                          "trades": sorted(t["id"] for t in by_ns.get(e["nettingSetId"], []))} for e in exposures),
                        key=lambda r: (r["runId"], r["nettingSetId"]))
    runs = {e["runId"]: e["asOfDate"] for e in exposures}
    first = min(runs.values()) if runs else "2026-06-01"

    def env(sid, day=first):
        return {"source": "ore", "sourceId": sid, "version": 1, "observedAt": f"{max(runs.values())}T18:00:00Z",
                "effectiveFrom": f"{day}T00:00:00Z", "run": RUN}

    def k(i):
        return {"tenant": TENANT, "id": i}

    def r(t, a, b, sid, day=first, **props):
        e = env(sid, day)
        return rel(t, a, b, {"tenant": TENANT, "source": "ore", "sourceId": sid, "version": 1},
                   observedAt=e["observedAt"], effectiveFrom=e["effectiveFrom"], run=RUN, **props)

    eff = Effect()
    ns_ids = sorted(set(defined) | set(by_ns) | {e["nettingSetId"] for e in exposures})
    cps = sorted({t["counterparty"] for t in trades})
    for c in cps:
        eff.nodes.append(node("Party", k(c), name=c, partyType="Company", **env(c)))
    for n in ns_ids:
        eff.nodes.append(node("NettingSet", k(n), legallyReviewed=n in defined,
                              csa=defined.get(n, {}).get("activeCsa", False), **env(n)))
        for c in sorted({t["counterparty"] for t in by_ns.get(n, [])}):
            eff.rels.append(r("WITH_COUNTERPARTY", ("NettingSet", k(n)), ("Party", k(c)), f"{n}>{c}"))
    for t in sorted(trades, key=lambda t: t["id"]):
        eff.nodes.append(node("BookedTrade", k(t["id"]), productType=t["tradeType"], **env(t["id"])))
        if t["nettingSetId"]:
            eff.rels.append(r("IN_NETTING_SET", ("BookedTrade", k(t["id"])), ("NettingSet", k(t["nettingSetId"])),
                              f"{t['id']}>{t['nettingSetId']}"))
    for run_id, day in sorted(runs.items()):
        eff.nodes.append(node("ExposureRun", k(run_id), runId=run_id, engine="ORE", asOfDate=day,
                              **env(run_id, day)))
    for e in exposures:
        eff.rels.append(r("EXPOSURE_IN", ("NettingSet", k(e["nettingSetId"])), ("ExposureRun", k(e["runId"])),
                          f"{e['nettingSetId']}@{e['runId']}", e["asOfDate"], epeMinor=e["peakEpeMinor"],
                          currency=CCY))
    eff.nodes.sort(key=lambda n: (n["label"], n["key"]["id"]))
    eff.rels.sort(key=lambda x: (x["type"], x["key"]["sourceId"]))
    outcome = {"runs": sorted(runs), "trades": len(trades), "nettingSets": len(ns_ids),
               "notLegallyReviewed": sorted(n for n in ns_ids if n not in defined),
               "standaloneTrades": sorted(standalone),
               "nettingSetsByCounterparty": {c: sorted({t["nettingSetId"] for t in trades
                                                        if t["counterparty"] == c and t["nettingSetId"]})
                                             for c in cps}}
    return Exchange(normalized=normalized, effect=eff, outcome=outcome)


def parse(raw: bytes) -> tuple[list[dict], list[dict], list[dict]]:
    files = split_files(raw)
    return read_portfolio(files["portfolio.xml"]), read_netting(files["netting.xml"]), read_exposures(files)


def exchange(raw: bytes, case: str) -> Exchange:
    return build(*parse(raw))


LIVE_SCRIPT = r"""
import json, sys, ORE
p = ORE.Portfolio(); p.fromFile("/tmp/run/portfolio.xml")
trades = []
for tid in p.ids():
    t = p.get(tid)
    e = t.envelope()
    trades.append({"id": t.id(), "tradeType": t.tradeType(), "counterparty": e.counterparty(),
                   "nettingSetId": e.nettingSetId()})
m = ORE.NettingSetManager(); m.fromFile("/tmp/run/netting.xml")
# uniqueKeys() is empty in the 1.8.18.0 binding: ask ORE about every netting set ID the run names
ids = sorted({t["nettingSetId"] for t in trades if t["nettingSetId"]} | set(sys.argv[1:]))
sets = [{"id": m.get(k).nettingSetId(), "activeCsa": bool(m.get(k).activeCsaFlag())} for k in ids if m.has(k)]
print(json.dumps({"version": ORE.__version__, "trades": trades, "sets": sets}))
"""


def live_check(env) -> LiveResult:
    raw = (HERE / "fixtures/happy.ore.txt").read_bytes()
    files = split_files(raw)
    env.exec("ore", "mkdir", "-p", "/tmp/run")
    for name in ("portfolio.xml", "netting.xml"):
        env.exec("ore", "sh", "-c", f"cat > /tmp/run/{name}", stdin=files[name])
    env.exec("ore", "sh", "-c", "cat > /tmp/check.py", stdin=LIVE_SCRIPT)
    named = sorted({e["nettingSetId"] for e in read_exposures(files)})
    out = json.loads(env.exec("ore", "python", "/tmp/check.py", *named, timeout=300).strip().splitlines()[-1])
    x = build(out["trades"], out["sets"], read_exposures(files))
    return LiveResult(version=out["version"], exchange=x,
                      detail={"engine": "ORE Portfolio.fromFile and NettingSetManager.fromFile",
                              "tradesParsed": len(out["trades"]), "nettingSetsParsed": len(out["sets"])})


CONTRACT = Contract(
    id="T52",
    source_format="ORE run directory as one file ('==> path <==' headers): portfolio.xml and netting.xml (ORE XML) "
                  "and <runId>/exposure_nettingset_<id>.csv (ORE exposure output)",
    ontology="trading",
    cases=[Case("happy", "fixtures/happy.ore.txt",
                "One counterparty with two reviewed netting sets (one with a CSA) and three FX forwards; one ORE run's "
                "exposure per netting set becomes an EXPOSURE_IN with peak EPE (4,125,075 and 12,040,000 minor)."),
           Case("edge", "fixtures/edge.ore.txt",
                "README acceptance: two runs of the same netting set keep their run IDs and separate EPEs; an exposure "
                "for T52-NS-LYRA-9, which netting.xml does not define, is kept but not legally reviewed; a trade "
                "without a NettingSetId stands alone; ORION's two netting sets are never merged.")],
    exchange=exchange,
    live=Live(kind="service", version="1.8.18.0", check=live_check, compose="live/compose.yml",
              note="python:3.12.16-slim-trixie with the open-source-risk-engine 1.8.18.0 wheel (manylinux aarch64); "
                   "ORE parses the portfolio and netting definitions, no simulation"),
    activation="Point the adapter at an ORE run's Input and Output directories (portfolio.xml, netting.xml, "
               "exposure_nettingset_*.csv), one directory per run ID.",
    upstream="ORE 1.8.18.0",
    license="Modified BSD (ORE license)",
)
