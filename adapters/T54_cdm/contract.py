"""T54 FINOS Common Domain Model (CDM): lifecycle events → trades linked by predecessor UTIs (README T54).

Source: CDM BusinessEvent JSON in the Rune JSON serialisation of cdm-java 7.x ("@model", "@type", "@key", "@data",
"@ref:external"), one event per line as a trade repository or CCP feed delivers them. Each event carries its intent,
eventQualifier, eventDate, the prior trade state (instruction.before) and the resulting trade states (after), with
their parties (LEI), counterparty roles, UTIs, notional and position state.

Normalized: one record per distinct event (README "event, priorState, parties"): before and after states, each after
state with its predecessor UTI when the event created a new trade (novation, allocation).
Effect (supervision bundle): a CdmLifecycleEvent per original event (never merged or overwritten; README "Preserve
original events"), a CdmTrade per UTI, CDM_BEFORE / CDM_AFTER from the event to the trades with the position state,
CDM_SUCCEEDS from a new trade to its predecessor, and CDM_COUNTERPARTY to the party's ReportedIdentifier (LEI; the
register resolves it to a Party). Outcome: redelivered events (same @key) are counted once and listed; notional is
checked across novations and allocations; an event that moves a closed or cancelled trade (an impossible state
transition) is kept as an event but quarantined: its states are not applied.

Live (library): the real CDM Java distribution (org.finos.cdm:cdm-java 7.13.0 from Maven Central) deserialises every
happy event, validates it with the CDM's generated validators and writes it back; the adapter reads what the CDM wrote.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t54"
TENANT = "N"
SOURCE = "cdm"
TERMINAL = ("Closed", "Cancelled")
CONSERVING = ("Allocation", "Novation")  # qualifiers whose new trades must carry the prior notional in full
CDM_VERSION = "7.13.0"


def _data(v):
    """A Rune field with metadata ({"@data": x, "@scheme": ...}) or a plain value."""
    return v.get("@data") if isinstance(v, dict) else v


def _quantity(trade: dict) -> tuple[float | None, str | None]:
    for lot in trade.get("tradeLot", []):
        for pq in lot.get("priceQuantity", []):
            q = pq.get("quantity")
            for x in q if isinstance(q, list) else [q] if q else []:
                x = x.get("@data", x) if "value" not in x else x
                ccy = _data(x.get("unit", {}).get("currency"))
                return float(x["value"]), ccy
    return None, None


def trade_state(ts: dict) -> dict:
    """One CDM TradeState → uti, parties (LEI by counterparty role), notional, position state."""
    t = ts.get("trade", {})
    uti = None
    for ident in t.get("tradeIdentifier", []):
        if ident.get("identifierType", "UniqueTransactionIdentifier") == "UniqueTransactionIdentifier":
            uti = next((_data(a["identifier"]) for a in ident.get("assignedIdentifier", [])), None)
            if uti:
                break
    leis = {}
    for p in t.get("party", []):
        lei = next((_data(i["identifier"]) for i in p.get("partyId", [])
                    if i.get("identifierType") == "LEI" or "iso17442" in str(i["identifier"].get("@scheme", ""))),
                   None)
        leis[p.get("@key:external")] = lei
    parties = sorted(({"role": c["role"], "lei": leis.get(c["partyReference"].get("@ref:external"))}
                      for c in t.get("counterparty", [])), key=lambda x: x["role"])
    notional, ccy = _quantity(t)
    st = ts.get("state", {})
    asset = next((_data(x["primaryAssetClass"]) for x in t.get("product", {}).get("taxonomy", [])
                  if "primaryAssetClass" in x), None)
    return {"uti": uti, "positionState": st.get("positionState"),
            "closedState": (st.get("closedState") or {}).get("state"), "notional": notional, "currency": ccy,
            "tradeDate": _data(t.get("tradeDate")), "assetClass": asset, "parties": parties}


def parse(raw: bytes) -> tuple[list[dict], dict]:
    """CDM BusinessEvent JSON lines → distinct events in delivery order, plus duplicates and conflicts."""
    events, seen, duplicates, conflicts, lines = [], {}, [], [], 0
    for line in raw.decode().splitlines():
        if not line.strip():
            continue
        lines += 1
        doc = json.loads(line)
        key = doc.get("@key")
        if key in seen:
            (duplicates if seen[key] == doc else conflicts).append(key)
            continue
        seen[key] = doc
        before = [trade_state(i["before"]) for i in doc.get("instruction", []) if isinstance(i.get("before"), dict)
                  and "trade" in i["before"]]
        after = [trade_state(a) for a in doc.get("after", [])]
        prior = {b["uti"] for b in before}
        for a in after:
            a["predecessor"] = next(iter(sorted(prior))) if a["uti"] not in prior and len(prior) == 1 else None
        events.append({"eventId": key, "intent": doc.get("intent"), "eventQualifier": doc.get("eventQualifier"),
                       "eventDate": doc.get("eventDate"), "before": before, "after": after})
    return events, {"lines": lines, "duplicates": sorted(duplicates), "conflicts": sorted(conflicts)}


def normalized(events: list[dict]) -> list[dict]:
    out = []
    for e in events:
        out.append({"eventId": e["eventId"], "intent": e["intent"], "eventQualifier": e["eventQualifier"],
                    "eventDate": e["eventDate"],
                    "before": sorted(({"uti": b["uti"], "positionState": b["positionState"]} for b in e["before"]),
                                     key=lambda x: x["uti"]),
                    "after": sorted(({k: a[k] for k in ("uti", "positionState", "closedState", "notional",
                                                         "currency", "predecessor", "parties")} for a in e["after"]),
                                    key=lambda x: x["uti"])})
    return sorted(out, key=lambda r: (r["eventDate"], r["eventId"]))


def lifecycle(events: list[dict], tenant: str = TENANT, run: str = RUN, source: str = SOURCE) -> tuple[Effect, dict]:
    """Apply the events in event-date order (stable for delivery order) and build the graph effect."""
    order = sorted(range(len(events)), key=lambda i: (events[i]["eventDate"], i))
    state: dict[str, str] = {}
    trades: dict[str, dict] = {}
    idents: dict[str, str] = {}
    eff = Effect()
    rels: list[dict] = []
    succ, checks, quarantined = [], [], []
    cps: dict[tuple, dict] = {}

    def env(day: str, sid: str) -> dict:
        return {"source": source, "sourceId": sid, "version": 1, "observedAt": f"{day}T00:00:00Z",
                "effectiveFrom": f"{day}T00:00:00Z", "run": run}

    for i in order:
        e = events[i]
        day, eid = e["eventDate"], e["eventId"]
        q = e["eventQualifier"] or e["intent"]
        bad = [{"eventId": eid, "uti": a["uti"], "from": state[a["uti"]], "to": a["positionState"]}
               for a in e["after"] if state.get(a["uti"]) in TERMINAL]
        eff.nodes.append(node("CdmLifecycleEvent", {"tenant": tenant, "id": eid}, intent=e["intent"],
                              eventQualifier=e["eventQualifier"], eventDate=day, **env(day, eid)))
        if bad:
            quarantined += bad
            continue
        for s in e["before"] + e["after"]:
            t = trades.setdefault(s["uti"], {"tradeDate": s["tradeDate"], "assetClass": s["assetClass"], "first": day})
            for p in s["parties"]:
                idents.setdefault(p["lei"], day)
        for b in e["before"]:
            rels.append(rel("CDM_BEFORE", ("CdmLifecycleEvent", {"tenant": tenant, "id": eid}),
                            ("CdmTrade", {"tenant": tenant, "id": b["uti"]}),
                            {"tenant": tenant, "source": source, "sourceId": f"{eid}>before>{b['uti']}", "version": 1},
                            positionState=b["positionState"], **{k: v for k, v in env(day, "").items()
                                                                 if k not in ("source", "sourceId", "version")}))
        for a in e["after"]:
            rels.append(rel("CDM_AFTER", ("CdmLifecycleEvent", {"tenant": tenant, "id": eid}),
                            ("CdmTrade", {"tenant": tenant, "id": a["uti"]}),
                            {"tenant": tenant, "source": source, "sourceId": f"{eid}>after>{a['uti']}", "version": 1},
                            positionState=a["positionState"], closedState=a["closedState"], notional=a["notional"],
                            currency=a["currency"], **{k: v for k, v in env(day, "").items()
                                                       if k not in ("source", "sourceId", "version")}))
            state[a["uti"]] = a["positionState"]
            if a["predecessor"]:
                succ.append([a["predecessor"], a["uti"], q])
                rels.append(rel("CDM_SUCCEEDS", ("CdmTrade", {"tenant": tenant, "id": a["uti"]}),
                                ("CdmTrade", {"tenant": tenant, "id": a["predecessor"]}),
                                {"tenant": tenant, "source": source, "sourceId": f"{eid}:{a['predecessor']}>{a['uti']}",
                                 "version": 1}, eventId=eid, eventQualifier=q,
                                **{k: v for k, v in env(day, "").items() if k not in ("source", "sourceId", "version")}))
            for p in a["parties"]:
                cps.setdefault((a["uti"], p["role"]), {"lei": p["lei"], "day": day})
        if q in CONSERVING:
            prior = sum(b["notional"] or 0 for b in e["before"])
            new = sum(a["notional"] or 0 for a in e["after"] if a["predecessor"])
            checks.append({"eventId": eid, "eventQualifier": q, "before": prior, "after": new,
                           "conserved": prior == new})
    for uti, t in sorted(trades.items()):
        eff.nodes.append(node("CdmTrade", {"tenant": tenant, "id": uti}, uti=uti, tradeDate=t["tradeDate"],
                              assetClass=t["assetClass"], source=source, sourceId=uti, version=1,
                              observedAt=f"{t['first']}T00:00:00Z",
                              effectiveFrom=f"{t['tradeDate'] or t['first']}T00:00:00Z", run=run))
    for lei, day in sorted(idents.items()):
        eff.nodes.append(node("ReportedIdentifier", {"tenant": tenant, "id": f"LEI:{lei}"}, scheme="LEI", value=lei,
                              source=source, sourceId=f"LEI:{lei}", version=1, observedAt=f"{day}T00:00:00Z",
                              effectiveFrom=f"{day}T00:00:00Z", run=run))
    for (uti, role), cp in sorted(cps.items()):
        rels.append(rel("CDM_COUNTERPARTY", ("CdmTrade", {"tenant": tenant, "id": uti}),
                        ("ReportedIdentifier", {"tenant": tenant, "id": f"LEI:{cp['lei']}"}),
                        {"tenant": tenant, "source": source, "sourceId": f"{uti}>{role}", "version": 1}, role=role,
                        observedAt=f"{cp['day']}T00:00:00Z", effectiveFrom=f"{cp['day']}T00:00:00Z", run=run))
    eff.nodes.sort(key=lambda n: (n["label"], n["key"]["id"]))
    eff.rels = sorted(rels, key=lambda r: (r["type"], r["key"]["sourceId"]))
    terminal = {}
    for e in events:
        for a in e["after"]:
            if a["positionState"] in TERMINAL and not any(x["eventId"] == e["eventId"] for x in quarantined):
                terminal[a["uti"]] = a["closedState"] or a["positionState"]
    by_q: dict[str, int] = {}
    for e in events:
        k = e["eventQualifier"] or e["intent"]
        by_q[k] = by_q.get(k, 0) + 1
    outcome = {"events": len(events), "byQualifier": dict(sorted(by_q.items())), "trades": len(trades),
               "successions": sorted(succ), "terminal": dict(sorted(terminal.items())),
               "notionalChecks": sorted(checks, key=lambda c: c["eventId"]),
               "quarantined": sorted(quarantined, key=lambda x: (x["eventId"], x["uti"]))}
    return eff, outcome


def exchange(raw: bytes, case: str) -> Exchange:
    events, meta = parse(raw)
    eff, outcome = lifecycle(events)
    outcome = {"lines": meta["lines"], "duplicates": meta["duplicates"], "conflicts": meta["conflicts"], **outcome}
    return Exchange(normalized=normalized(events), effect=eff, outcome=outcome)


def live_check(env) -> LiveResult:
    """Build live/ (a Maven project depending on org.finos.cdm:cdm-java), run its CdmRoundTrip on the happy fixture:
    the CDM deserialises each event into cdm.event.common.BusinessEvent, validates it with RosettaTypeValidator
    (Guice-wired by CdmRuntimeModule) and serialises it back. The adapter then reads the CDM's own output."""
    from adapters.contract.live import LiveUnavailable

    if shutil.which("mvn") is None or shutil.which("java") is None:
        raise LiveUnavailable("java and mvn are needed for the CDM Java distribution")
    with tempfile.TemporaryDirectory(prefix="cf-live-t54-") as tmp:  # build outside the repository
        work = Path(tmp)
        shutil.copy(HERE / "live/pom.xml", work / "pom.xml")
        shutil.copytree(HERE / "live/src", work / "src")
        env.run("mvn", "-q", "-B", "compile", "dependency:build-classpath",
                f"-Dmdep.outputFile={work / 'classpath.txt'}", cwd=work, timeout=900)
        cp = f"{work / 'target/classes'}:{(work / 'classpath.txt').read_text().strip()}"
        written = work / "happy.roundtrip.jsonl"
        r = subprocess.run(["java", "-Xmx512m", "-cp", cp, "cf.live.CdmRoundTrip",
                            str(HERE / "fixtures/happy.cdm.jsonl"), str(written)],
                           capture_output=True, text=True, timeout=300, check=False)
        if r.returncode != 0:
            raise RuntimeError(f"CdmRoundTrip exit {r.returncode}: {r.stderr.strip()[-1200:]}")
        roundtrip = written.read_bytes()
    summary = json.loads(next(line for line in r.stdout.splitlines() if line.startswith("{")))
    failures = [f for e in summary["events"] for f in e["failures"]]
    if failures:
        raise RuntimeError(f"the CDM validator rejected the happy fixture: {failures[:5]}")
    return LiveResult(version=summary["cdmVersion"], exchange=exchange(roundtrip, "happy"),
                      detail={"events": summary["events"], "validationChecks": sum(e["checks"]
                                                                                   for e in summary["events"]),
                              "validationFailures": 0, "artifact": f"org.finos.cdm:cdm-java:{CDM_VERSION}"})


CONTRACT = Contract(
    id="T54",
    source_format="FINOS CDM BusinessEvent JSON (Rune JSON serialisation of cdm-java 7.x), one event per line",
    ontology="supervision",
    cases=[Case("happy", "fixtures/happy.cdm.jsonl",
                "A contract formation, a full novation of T54-UTI-001 from Birch to Cedar (new UTI T54-UTI-002, the "
                "original closed as Novated) and a second formation: events preserved one to one, the new trade "
                "linked to its predecessor, notional conserved. All three events pass the CDM's own validators "
                "(live)."),
           Case("edge", "fixtures/edge.cdm.jsonl",
                "README acceptance: preserve original events; test novations, allocations and cancellations. A block "
                "is allocated to two funds (notional 30m = 20m + 10m conserved, block closed as Allocated), one "
                "allocation is novated, the other cancelled; the allocation event is delivered twice and kept once "
                "(listed as a duplicate); a later terms amendment on the allocated block (Closed -> Formed) is an "
                "impossible transition: the event node is preserved, its states are quarantined, not applied.")],
    exchange=exchange,
    live=Live(kind="library", version=CDM_VERSION, check=live_check, compare="exact",
              note="org.finos.cdm:cdm-java 7.13.0 from Maven Central, in a JVM: RuneJsonObjectMapper read, "
                   "RosettaTypeValidator (CdmRuntimeModule) validation, write back; version from the jar's Maven "
                   "metadata"),
    activation="Subscribe to the trade repository's or CCP's CDM event feed (Kafka topic or file drop of "
               "BusinessEvent JSON lines) and run the adapter per batch; LEIs resolve to parties through the "
               "register's ReportedIdentifier nodes. Pin the cdm-java version the producer uses.",
    upstream="FINOS CDM 7.13.0 (cdm-java, Rune JSON serialisation)",
    license="Community Specification License 1.0 (as the cdm-parent POM states)",
)
