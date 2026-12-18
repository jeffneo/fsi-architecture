"""T61 Deephaven Core: ticking table updates (symbol, time, issuer) → flagged row deltas (README T61).

Source: Deephaven table update notifications as JSON Lines, one line per update cycle of a keyed table: the rows the
cycle added, removed and modified, and the modified rows' previous values (TableUpdate.added(), removed(),
modified(), modified_prev() of a deephaven.table_listener listener), columns Symbol, Time, Issuer, PriceMinor.
Normalized: one record per row change: step, change (added, removed, modified), symbol, issuer, previous issuer,
time, price, whether the row is flagged (its issuer is on the watch list the graph returns) and whether it arrived
late.
Effect: none (operational): flags go back to the live tables; the outcome is the flag set after each cycle.

README acceptance: "Handle removed rows, consistent snapshots and delayed updates." A removed row clears its flag; a
modified row is re-evaluated on its new issuer (an issuer change can flag or unflag it); each cycle is applied as a
whole, so the flag set after a cycle is a consistent snapshot, never a half-applied one; a row whose time is older
than the latest time already seen is marked delayed and still applied.

Live: Deephaven server 43.3 (ghcr.io/deephaven/server, application mode, live/app) builds a keyed input table,
replays the happy fixture's cycles into it as upserts and deletes, and records what its own table listener reports;
the adapter must give expected/happy.json from that record.
"""

from __future__ import annotations

import json
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
WATCH = {"T61-ISS-ORION"}  # issuers the graph flags (indirect exposure), as returned to the live tables


def exchange(raw: bytes, case: str) -> Exchange:
    cycles = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
    current: dict[str, dict] = {}
    latest = ""
    normalized, snapshots, delayed, unflagged = [], [], [], []
    for c in sorted(cycles, key=lambda c: c["step"]):
        prev = {r["Symbol"]: r for r in c.get("modifiedPrev", [])}
        changes = ([("removed", r) for r in c.get("removed", [])] + [("added", r) for r in c.get("added", [])]
                   + [("modified", r) for r in c.get("modified", [])])
        cycle_latest = latest
        for kind, r in changes:
            was = current.get(r["Symbol"])
            late = kind != "removed" and latest != "" and r["Time"] < latest
            rec = {"step": c["step"], "change": kind, "symbol": r["Symbol"], "issuer": r["Issuer"],
                   "prevIssuer": prev[r["Symbol"]]["Issuer"] if kind == "modified" else None, "time": r["Time"],
                   "priceMinor": r["PriceMinor"], "flagged": kind != "removed" and r["Issuer"] in WATCH,
                   "delayed": late}
            normalized.append(rec)
            if late:
                delayed.append({"step": c["step"], "symbol": r["Symbol"], "time": r["Time"], "latestSeen": latest})
            if was and was["Issuer"] in WATCH and not rec["flagged"]:
                unflagged.append({"step": c["step"], "symbol": r["Symbol"], "reason": kind})
            if kind == "removed":
                current.pop(r["Symbol"], None)
            else:
                current[r["Symbol"]] = r
                cycle_latest = max(cycle_latest, r["Time"])
        latest = cycle_latest
        snapshots.append({"step": c["step"], "rows": len(current),
                          "flagged": sorted(s for s, r in current.items() if r["Issuer"] in WATCH)})
    outcome = {"cycles": len(cycles), "rowChanges": len(normalized), "snapshots": snapshots,
               "delayed": delayed, "unflagged": unflagged, "watchList": sorted(WATCH)}
    return Exchange(normalized=sorted(normalized, key=lambda r: (r["step"], r["change"], r["symbol"])), effect=None,
                    outcome=outcome)


def live_check(env) -> LiveResult:
    out = env.wait_for(lambda: env.exec("deephaven", "sh", "-c",
                                        "test -f /tmp/t61/done && cat /tmp/t61/deltas.jsonl"), 240, 3)
    version = env.exec("deephaven", "cat", "/tmp/t61/version").strip()
    return LiveResult(version=version, exchange=exchange(out.encode(), "happy"),
                      detail={"server": "ghcr.io/deephaven/server:43.3, application mode", "table": "keyed input table",
                              "cycles": len(out.splitlines())})


CONTRACT = Contract(
    id="T61",
    source_format="Deephaven table update notifications (added, removed, modified, modifiedPrev rows per update "
                  "cycle) as JSON Lines; columns Symbol, Time, Issuer, PriceMinor",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.jsonl",
                "Three cycles of a keyed tick table: three rows added (two with the watched issuer flagged), a price "
                "update, then a new row and another update. Flags after each cycle: AAA and CCC."),
           Case("edge", "fixtures/edge.jsonl",
                "README acceptance: a removed row (CCC) clears its flag; a cycle that changes AAA's issuer away from "
                "the watch list and BBB's onto it is applied whole (flags go from AAA to BBB with no half-applied "
                "state); a later update to AAA with an older time is marked delayed and still applied.")],
    exchange=exchange,
    live=Live(kind="service", version="43.3", check=live_check, compose="live/compose.yml",
              note="ghcr.io/deephaven/server:43.3 (arm64), application mode script live/app/t61.py, -Xmx1g"),
    activation="Attach the Python listener (live/app/t61.py) to the production ticking table, or export its updates "
               "at an interval; return issuer flags from the graph as a table the listener joins.",
    upstream="Deephaven Core 43.3",
    license="Deephaven Community License 1.0 (server); Apache-2.0 (APIs)",
)
