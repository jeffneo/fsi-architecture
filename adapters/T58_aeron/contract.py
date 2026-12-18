"""T58 Aeron: an independent replay stream of the router's FIX drop copy → order and venue links (README T58).

Source: Aeron data frames as an Aeron Archive recording segment stores them (adapters/T58_aeron/frames.py): a
32-byte data header (frame length, flags, type, term offset, session, stream, term) and the payload, aligned to 32
bytes. The payloads here are the router's FIX 4.4 execution reports, so the replay is an independent copy of the
drop copy, consumed by a subscriber that never sits in the order path.
Normalized: one record per data frame: stream, position, frame length, FIX session, MsgSeqNum, ClOrdID (the README's
orderId), ExecID and ExecType.
Effect (trading bundle): the same order, execution and venue-trade graph as T56/T57, with source "aeron-replay".

README acceptance: "Measure subscriber lag and sequence gaps without blocking publishers." The fixture shows the gap
part: a frame missing from the subscriber's capture is a jump in stream position (288 bytes at 864) and a FIX
sequence gap (seq 4), both reported; the replace it carried is missing, so its chain link is reported unresolved.
Lag and non-blocking cannot be shown by a file: the live check measures them (publisher position minus subscriber
position while a slow subscriber reads; back-pressured offers counted) with a real embedded media driver.

Live: a small Java program (live/pom.xml, aeron-all 1.54.4 from Maven Central) starts an embedded media driver,
publishes each happy payload on an IPC publication and captures what a separate subscriber thread receives, writing
the received frames back in the same layout from Aeron's own frame headers. The adapter must give
expected/happy.json from that capture.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult
from adapters.T56_quickfix.fix import (
    FixError,
    dedupe,
    execution_report,
    order_graph,
    order_key,
    parse_message,
    sequence_gaps,
)
from adapters.T57_quickfixj.contract import mvn
from adapters.T58_aeron.frames import read_frames

HERE = Path(__file__).parent
RUN = "x-t58"
AERON = "1.54.4"


def parse(raw: bytes) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Frames → (normalized records, execution reports, position gaps, rejected payloads)."""
    frames, gaps = read_frames(raw)
    normalized, reports, rejected = [], [], []
    for i, fr in enumerate(frames, start=1):
        try:
            f = parse_message(fr["payload"])
        except FixError as e:
            rejected.append({"position": fr["position"], "reason": str(e)})
            continue
        r = execution_report(f)
        r["line"] = i
        reports.append(r)
        normalized.append({"streamId": fr["streamId"], "position": fr["position"], "frameLength": fr["frameLength"],
                           "fixSession": r["session"], "seq": r["seq"], "clOrdId": r["clOrdId"],
                           "execId": r["execId"], "execType": r["execType"]})
    return sorted(normalized, key=lambda r: (r["streamId"], r["position"])), reports, gaps, rejected


def exchange(raw: bytes, case: str) -> Exchange:
    normalized, reports, gaps, rejected = parse(raw)
    distinct, replays = dedupe(reports)
    eff, unresolved = order_graph(distinct, RUN, source="aeron-replay")
    origin: dict[str, bool] = {}
    for r in distinct:
        k = order_key(r["session"], r["tradeDate"], r["clOrdId"])
        origin[k] = origin.get(k, False) or r["execType"] == "new" or bool(r.get("origClOrdId"))
    end = max((n["position"] + ((n["frameLength"] + 31) & ~31) for n in normalized), default=0)
    outcome = {"frames": len(normalized), "endPosition": end, "positionGaps": gaps,
               "sequenceGaps": sequence_gaps(reports), "rejected": rejected, "replaysDropped": len(replays),
               "unresolvedLinks": unresolved,
               "ordersWithoutOrigin": sorted(k for k, v in origin.items() if not v)}
    return Exchange(normalized=normalized, effect=eff, outcome=outcome)


def live_check(env) -> LiveResult:
    out_file = Path(tempfile.gettempdir()) / "cf-live-t58-capture.aeron"
    out_file.unlink(missing_ok=True)
    out = mvn(HERE / "live", "compile", "exec:exec", f"-Din={HERE / 'fixtures/happy.aeron'}", f"-Dout={out_file}")
    info = json.loads(next(line[5:] for line in out.splitlines() if line.startswith("INFO ")))
    return LiveResult(version=info.pop("version"), exchange=exchange(out_file.read_bytes(), "happy"), detail=info)


CONTRACT = Contract(
    id="T58",
    source_format="Aeron data frames (32-byte data header, 32-byte alignment; Archive recording segment layout) "
                  "carrying FIX 4.4 execution reports",
    ontology="trading",
    cases=[Case("happy", "fixtures/happy.aeron",
                "Five frames of the router's replay stream (stream 1001): a parent order, a routed child, a partial "
                "fill, a replace and a second fill. Positions 0..1472 are contiguous; the child links to its parent "
                "(526) and the replacement to the child (41)."),
           Case("edge", "fixtures/edge.aeron",
                "README acceptance, gap part: the frame at position 864 (seq 4, the replace) never reached the "
                "subscriber. The adapter reports a 288-byte position gap and FIX sequence gap 4, and the cancel's "
                "link to T58-C2 resolves while T58-C2 has no known origin (its link to T58-C1 is missing, reported, not guessed). Subscriber lag and "
                "publisher non-blocking are measured only in the live check.")],
    exchange=exchange,
    live=Live(kind="library", version=AERON, check=live_check, compare="exact",
              note="aeron-all 1.54.4 (Maven Central), embedded media driver, IPC publication, subscriber thread; "
                   "detail records subscriber lag and back-pressured offers"),
    activation="Run the subscriber against the venue's Aeron Archive (replay of the recording) or a spy "
               "subscription on the media driver; it only reads, so publishers are never blocked. Forward the "
               "summaries to Kafka.",
    upstream="Aeron 1.54.4; FIX 4.4 payloads",
    license="Apache-2.0",
)
