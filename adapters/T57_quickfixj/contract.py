"""T57 QuickFIX/J: FIX execution reports → linked order and fill events (README T57).

Source: a FIX 4.4 drop-copy log (ExecutionReport 35=8, SOH-delimited, one per line; framing checked as in T56).
Normalized: the Java event DTO the README names (tags 11, 41, 17, 32): one record per distinct execution report
with its scoped order key, the scoped key of the order it replaces or cancels (41), the chain root, ExecID, ExecType
and LastQty.
Effect (trading bundle): the same order, execution and venue-trade graph as T56, with REPLACES links along each
cancel/replace chain.

README acceptance: "Scope IDs by session and date. Resolve cancel and replace chains." Order keys are
session|tradeDate|ClOrdID and execution keys session|tradeDate|ExecID, so the same ClOrdID or ExecID reused on
another trade date or another session is a different order or fill. A chain is followed through 41=OrigClOrdID
within its own scope; a link whose predecessor was never seen is reported as unresolved, never guessed.

Live: a small Java program (live/pom.xml, QuickFIX/J 3.0.2 from Maven Central) parses each happy message with
QuickFIX/J's FIX 4.4 data dictionary (validation on), builds the event DTOs in Java (its own chain resolution) and
prints them with the messages it re-serializes. The DTOs must equal expected/happy.json's normalized records; the
effect and outcome come from the adapter run on the re-serialized messages.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult
from adapters.contract.live import LiveUnavailable
from adapters.T56_quickfix.fix import SOH, dedupe, order_graph, order_key, read_drop_copy, resolve_chains

HERE = Path(__file__).parent
RUN = "x-t57"
QFJ = "3.0.2"


def events(reports: list[dict]) -> list[dict]:
    """The Java event DTO: scoped keys and the chain each event belongs to."""
    pred, root, _ = resolve_chains(reports)
    out = []
    for r in reports:
        k = order_key(r["session"], r["tradeDate"], r["clOrdId"])
        out.append({"session": r["session"], "tradeDate": r["tradeDate"], "orderKey": k, "origOrderKey": pred.get(k),
                    "chainRoot": root[k], "execId": r["execId"], "execType": r["execType"], "lastQty": r["lastQty"]})
    return sorted(out, key=lambda e: (e["session"], e["tradeDate"], e["chainRoot"], e["orderKey"], e["execId"]))


def chains(reports: list[dict]) -> list[dict]:
    _pred, root, unresolved = resolve_chains(reports)
    missing = {u["orderKey"] for u in unresolved}
    by_root: dict[str, list[dict]] = {}
    for r in sorted(reports, key=lambda r: (r["transactTime"], r["seq"])):
        by_root.setdefault(root[order_key(r["session"], r["tradeDate"], r["clOrdId"])], []).append(r)
    out = []
    for k, rs in sorted(by_root.items()):
        fills = [r for r in rs if r["execType"] == "trade"]
        members = list(dict.fromkeys(order_key(r["session"], r["tradeDate"], r["clOrdId"]) for r in rs))
        out.append({"root": k, "orders": members, "fills": len(fills),
                    "filledQty": sum(r["lastQty"] or 0 for r in fills), "lastExecType": rs[-1]["execType"],
                    "resolved": not (set(members) & missing)})
    return out


def reused_ids(reports: list[dict]) -> dict:
    """IDs that occur in more than one (session, trade date) scope: merging on the bare ID would lose events."""
    def multi(field):
        scopes: dict[str, set] = {}
        for r in reports:
            scopes.setdefault(r[field], set()).add((r["session"], r["tradeDate"]))
        return sorted(k for k, v in scopes.items() if len(v) > 1)
    return {"clOrdId": multi("clOrdId"), "execId": multi("execId")}


def exchange(raw: bytes, case: str) -> Exchange:
    reports, rejected = read_drop_copy(raw)
    distinct, replays = dedupe(reports)
    eff, unresolved = order_graph(distinct, RUN)
    outcome = {"distinctExecutions": len(distinct), "replaysDropped": len(replays), "rejected": rejected,
               "chains": chains(distinct), "unresolvedLinks": unresolved, "idsReusedAcrossScopes": reused_ids(distinct)}
    return Exchange(normalized=events(distinct), effect=eff, outcome=outcome)


def mvn(project: Path, *args: str, timeout: int = 900) -> str:
    """Run the live/ Maven project; build output goes to a temp dir, never into the repository."""
    build = Path(tempfile.gettempdir()) / f"cf-live-{project.parent.name}"
    cmd = ["mvn", "-q", "-B", f"-Dcf.build.dir={build}", "-f", str(project / "pom.xml"), *args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError as e:
        raise LiveUnavailable("mvn is not installed") from e
    if r.returncode != 0:
        raise RuntimeError(f"maven: exit {r.returncode}: {(r.stdout + r.stderr)[-1500:]}")
    return r.stdout


def live_check(env) -> LiveResult:
    out = mvn(HERE / "live", "compile", "exec:java", f"-Dexec.args={HERE / 'fixtures/happy.fix'}")
    dtos, msgs, version = [], [], None
    for line in out.splitlines():
        if line.startswith("VERSION "):
            version = line.split()[1]
        elif line.startswith("DTO "):
            dtos.append(json.loads(line[4:]))
        elif line.startswith("MSG "):
            msgs.append(line[4:].replace("|", SOH.decode()))
    x = exchange("\n".join(msgs).encode() + b"\n", "happy")
    java = sorted(dtos, key=lambda e: (e["session"], e["tradeDate"], e["chainRoot"], e["orderKey"], e["execId"]))
    return LiveResult(version=version or "unknown", exchange=Exchange(normalized=java, effect=x.effect,
                                                                       outcome=x.outcome),
                      detail={"engine": "QuickFIX/J", "dictionary": "FIX44 (quickfixj-messages-fix44)",
                              "messagesParsed": len(msgs), "javaDtos": len(dtos)})


CONTRACT = Contract(
    id="T57",
    source_format="FIX 4.4 tag=value drop copy (ExecutionReport 35=8), SOH-delimited, one message per line",
    ontology="trading",
    cases=[Case("happy", "fixtures/happy.fix",
                "One order through a cancel/replace chain: a 400 fill, a replace to 800, a 200 fill, a replace to "
                "700, then a cancel. Four order versions resolve to one chain rooted at T57-O1 with 600 filled."),
           Case("edge", "fixtures/edge.fix",
                "README acceptance: the same ClOrdID T57-O1 and ExecIDs T57-E0/T57-E1 reused on the next trade "
                "date and on another session stay three separate orders and fills (scoped keys); a replace whose "
                "OrigClOrdID T57-O8 was never seen is reported unresolved, not attached to anything.")],
    exchange=exchange,
    live=Live(kind="library", version=QFJ, check=live_check, compare="exact",
              note="QuickFIX/J 3.0.2 (quickfixj-core, quickfixj-messages-fix44) from Maven Central, Java 21; "
                   "DTOs from Java, effect and outcome from the messages QuickFIX/J re-serializes"),
    activation="Run the Java adapter as a QuickFIX/J acceptor on the drop-copy session (or read its FileLog); "
               "publish the event DTOs to Kafka or load them with the trading bundle mappings.",
    upstream="FIX 4.4; QuickFIX/J 3.0.2",
    license="QuickFIX/J Software License (BSD-style)",
)
