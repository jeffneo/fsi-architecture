"""T60 Eclipse Collections: execution records grouped by scoped order key in bounded batches (README T60).

Source: JSON Lines fill records (orderKey, execId, lastQty, lastPx in 1/10^4 price units, transactTime), as the T57
adapter's event DTOs emit them; orderKey is already scoped session|tradeDate|ClOrdID.
Normalized: one record per source line: its order key and ExecID, quantities, whether it was a duplicate, and the
parameter batch it goes into (null for a duplicate).
Effect: none (operational): the batches are what a loader would submit as bounded query parameters.

README acceptance: "Limit memory use and retain multiple partial fills." Fills are grouped in a list multimap
orderKey → fills (every partial fill kept, in transact-time order; a plain map keyed by order would keep one), the
same ExecID under another order key is a different fill, an exact replay (same order key and ExecID) is dropped, and
batches hold at most BATCH records, so an order with more partial fills than a batch is split across batches without
losing any. The fixture shows the bound on batch size; the live check also runs the JVM with a 32 MB heap.

Live: a small Java program (live/pom.xml, eclipse-collections 13.0.0 from Maven Central) does the grouping with
MutableListMultimap and chunk(BATCH) and prints the normalized records; the outcome is rebuilt from them and must
equal expected/happy.json.
"""

from __future__ import annotations

import json
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult
from adapters.T57_quickfixj.contract import mvn

HERE = Path(__file__).parent
BATCH = 4
EC = "13.0.0"


def group(records: list[dict]) -> list[dict]:
    """The multimap and the batches, as the Java adapter does them."""
    seen, by_order, out = set(), {}, []
    for r in records:
        k = (r["orderKey"], r["execId"])
        dup = k in seen
        seen.add(k)
        rec = {"orderKey": r["orderKey"], "execId": r["execId"], "lastQty": r["lastQty"], "lastPx": r["lastPx"],
               "duplicate": dup, "batch": None}
        out.append(rec)
        if not dup:
            by_order.setdefault(r["orderKey"], []).append((r["transactTime"], rec))
    n = 0
    for key in sorted(by_order):
        for _, rec in sorted(by_order[key], key=lambda x: (x[0], x[1]["execId"])):
            rec["batch"] = n // BATCH + 1
            n += 1
    return sorted(out, key=lambda r: (r["orderKey"], r["execId"], r["duplicate"]))


def outcome(normalized: list[dict]) -> dict:
    kept = [r for r in normalized if not r["duplicate"]]
    orders: dict[str, list[dict]] = {}
    for r in kept:
        orders.setdefault(r["orderKey"], []).append(r)
    batches: dict[int, int] = {}
    for r in kept:
        batches[r["batch"]] = batches.get(r["batch"], 0) + 1
    return {"records": len(normalized), "fills": len(kept), "duplicates": len(normalized) - len(kept),
            "orders": len(orders), "maxFillsPerOrder": max((len(v) for v in orders.values()), default=0),
            "filledQtyByOrder": {k: sum(r["lastQty"] for r in v) for k, v in sorted(orders.items())},
            "batches": len(batches), "batchLimit": BATCH, "maxBatchSize": max(batches.values(), default=0),
            "singleValueMapWouldKeep": len(orders)}


def exchange(raw: bytes, case: str) -> Exchange:
    records = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
    normalized = group(records)
    return Exchange(normalized=normalized, effect=None, outcome=outcome(normalized))


def live_check(env) -> LiveResult:
    out = mvn(HERE / "live", "compile", "exec:exec", f"-Din={HERE / 'fixtures/happy.jsonl'}", f"-Dbatch={BATCH}")
    recs = [json.loads(line[4:]) for line in out.splitlines() if line.startswith("REC ")]
    info = json.loads(next(line[5:] for line in out.splitlines() if line.startswith("INFO ")))
    normalized = sorted(recs, key=lambda r: (r["orderKey"], r["execId"], r["duplicate"]))
    return LiveResult(version=info.pop("version"), exchange=Exchange(normalized=normalized, effect=None,
                                                                      outcome=outcome(normalized)), detail=info)


CONTRACT = Contract(
    id="T60",
    source_format="JSON Lines fill records (orderKey, execId, lastQty, lastPx, transactTime) from the T57 event DTOs",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.jsonl",
                "Six partial fills of three orders group into a multimap (3, 1 and 2 fills, every one kept) and two "
                "parameter batches of at most four records."),
           Case("edge", "fixtures/edge.jsonl",
                "README acceptance: an order with six partial fills is split across two batches of at most four "
                "without losing one; an exact replay of T60-F3 is dropped; T60-F1 under the next trade date's order "
                "key is a different fill. A single-value map keyed by order would keep 3 of the 8 fills. The memory "
                "limit itself is exercised only by the live check (32 MB heap).")],
    exchange=exchange,
    live=Live(kind="library", version=EC, check=live_check, compare="exact",
              note="eclipse-collections 13.0.0 (Maven Central), Java 21, -Xmx32m: MutableListMultimap and chunk()"),
    activation="Embed the grouping in the Java loader that consumes the T57 event stream; submit each batch as one "
               "UNWIND parameter list to Neo4j (bounded by BATCH records).",
    upstream="Eclipse Collections 13.0.0",
    license="EPL-1.0 OR EDL-1.0 (dual)",
)
