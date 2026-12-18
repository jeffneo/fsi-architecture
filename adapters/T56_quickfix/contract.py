"""T56 QuickFIX: FIX drop-copy execution reports → distinct order and execution events (README T56).

Source: a FIX 4.4 drop-copy log, one ExecutionReport (35=8) per line, SOH-delimited, as QuickFIX's file log writes
them; BodyLength (9) and CheckSum (10) are checked (adapters/T56_quickfix/fix.py says exactly which fields are read).
Normalized: one record per well-formed message with the README fields 11, 17, 37, 39, 55 and 150, plus session,
trade date, MsgSeqNum, PossDupFlag, LastQty and whether the message was a replay.
Effect (trading bundle): FixSession, TradingOrder (session|tradeDate|ClOrdID), ExecutionEvent, Account, Security and
VenueTrade nodes with their links; replays never create a second ExecutionEvent.

README acceptance: "Keep the graph outside the matching path. Deduplicate replayed messages." The adapter only reads
a drop copy (a copy the engine sends after the fact); it never sits in the order path. Deduplication: a report whose
(session, trade date, ExecID) was already accepted is a replay, whether it came back with PossDupFlag=Y or under a
new MsgSeqNum after a sequence reset. A PossDup report whose original never arrived is kept (it fills a gap).

Live: QuickFIX C++ 1.15.1 (Debian trixie's libquickfix) parses and validates every happy message with its FIX 4.4
data dictionary in a container (live/Dockerfile, live/check.cpp); the check reads back the messages QuickFIX
re-serializes and the adapter must give expected/happy.json from them. The quickfix Python binding (pip quickfix
1.15.1) was tried in python:3.12 first and does not build on arm64: at -O3 the compiler is killed compiling the
SWIG wrapper (QuickfixPython.cpp) in 1.5 GB, at -O0 the x86 'lock xadd' inline assembly fails.
"""

from __future__ import annotations

from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult
from adapters.T56_quickfix.fix import SOH, dedupe, order_graph, read_drop_copy

HERE = Path(__file__).parent
RUN = "x-t56"


def normalize(reports: list[dict], replays: list[dict]) -> list[dict]:
    replay_lines = {r["line"] for r in replays}
    out = [{"session": r["session"], "tradeDate": r["tradeDate"], "seq": r["seq"], "possDup": r["possDup"],
            "clOrdId": r["clOrdId"], "orderId": r["orderId"], "execId": r["execId"], "ordStatus": r["ordStatus"],
            "symbol": r["symbol"], "execType": r["execType"], "lastQty": r["lastQty"],
            "replay": r["line"] in replay_lines} for r in reports]
    return sorted(out, key=lambda r: (r["session"], r["tradeDate"], r["seq"], r["possDup"], r["execId"]))


def exchange(raw: bytes, case: str) -> Exchange:
    reports, rejected = read_drop_copy(raw)
    distinct, replays = dedupe(reports)
    eff, unresolved = order_graph(distinct, RUN)
    fills = [r for r in distinct if r["execType"] == "trade"]
    outcome = {"messages": len(reports) + len(rejected), "wellFormed": len(reports), "rejected": rejected,
               "replaysDropped": sorted(replays, key=lambda r: (r["session"], r["seq"], r["execId"])),
               "distinctExecutions": len(distinct), "fills": len(fills),
               "filledQty": sum(r["lastQty"] or 0 for r in fills), "unresolvedLinks": unresolved}
    return Exchange(normalized=normalize(reports, replays), effect=eff, outcome=outcome)


def live_check(env) -> LiveResult:
    """QuickFIX C++ (live/check.cpp) parses and validates every happy message; the adapter reads what it
    re-serializes. The version is the installed libquickfix package's upstream version."""
    raw = (HERE / "fixtures/happy.fix").read_bytes()
    out = env.exec("quickfix", "/opt/t56/check", stdin=raw)
    lines = out.splitlines()
    rejects = [line for line in lines if line.startswith("REJECT")]
    if rejects:
        raise RuntimeError(f"QuickFIX rejected happy messages: {rejects}")
    msgs = [line[4:].replace("|", SOH.decode()) for line in lines if line.startswith("MSG ")]
    pkg = env.exec("quickfix", "dpkg-query", "-W", "-f=${Version}", "libquickfix17t64").strip()
    return LiveResult(version=pkg.split("+")[0], exchange=exchange("\n".join(msgs).encode() + b"\n", "happy"),
                      detail={"engine": "QuickFIX C++ (libquickfix " + pkg + ")", "dictionary": "FIX44.xml from the "
                              "quickfix 1.15.1 sdist", "messagesParsed": len(msgs)})


CONTRACT = Contract(
    id="T56",
    source_format="FIX 4.4 tag=value drop copy (ExecutionReport 35=8), SOH-delimited, one message per line",
    ontology="trading",
    cases=[Case("happy", "fixtures/happy.fix",
                "Two orders on one broker drop copy: two partial fills then a cancel, and a full fill. Six distinct "
                "execution reports become orders, events and venue trades; the cancel request (41) replaces the "
                "original order."),
           Case("edge", "fixtures/edge.fix",
                "README acceptance 'Deduplicate replayed messages': a PossDup resend of a fill and a fill replayed "
                "under a new MsgSeqNum after a reset are dropped; a PossDup cancel whose original never arrived is "
                "kept; a message with a bad CheckSum is rejected and its good copy accepted. Only distinct "
                "executions count (3 fills, 900 shares). 'Keep the graph outside the matching path' is structural: "
                "the adapter reads a drop copy only; no fixture can show latency.")],
    exchange=exchange,
    live=Live(kind="service", version="1.15.1", check=live_check, compose="live/compose.yml",
              note="QuickFIX C++ 1.15.1 (libquickfix-dev 1.15.1+dfsg-4.3, Debian trixie) in a container built from "
                   "live/Dockerfile; FIX44.xml from the quickfix 1.15.1 sdist. Not the Python binding (does not "
                   "build on arm64)."),
    activation="Configure a QuickFIX acceptor (or the broker's drop-copy session) with a FileLog or a Kafka "
               "forwarder; run the adapter on the logged messages. It reads ExecutionReports only and is never in "
               "the order path.",
    upstream="FIX 4.4; QuickFIX 1.15.1",
    license="QuickFIX Software License (BSD-style)",
)
