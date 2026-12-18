"""Trading and exchanges bundle (README fixture bundle: FIX drop copy with session, trade date, order, replacement,
fill and sequence; "Replay partial fills and a cancel. Only distinct executions count."). Run s-trading; ontology
contracts/ontology/bundles/trading.yaml.

Sources in seed/fixtures/bundles/trading/:
  dropcopy.fix     FIX 4.4 drop copy (two broker sessions and the router), read and de-duplicated through T56
                   (PossDup and re-sequenced replays dropped), keys scoped and cancel/replace chains resolved by T57
  replay.aeron     the router's independent Aeron replay stream (T58 frames): fills the drop copy's sequence gaps
  reference.yaml   parties, accounts and holders, verified and unverified ownership, securities and issuers, sectors,
                   collateral held under netting sets, scopes
  settlement.yaml  allocations, standing settlement instruction versions, fails (S16)
  valuation.csv    the pricing system's valuation inputs and NPVs (T51 format), pricing.yaml booking dates and scopes
  ore-run.txt      an ORE run directory (T52): portfolio, netting definitions, exposure per netting set and run

Scenarios: S16 settlement failures, S17 market abuse triage, S18 market incident reconstruction, S19 targeted
repricing, S20 counterparty wrong-way risk.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from adapters.T51_quantlib.contract import dependency_effect
from adapters.T51_quantlib.valuation import price, read
from adapters.T52_ore.contract import build as ore_build
from adapters.T52_ore.contract import parse as ore_parse
from adapters.T56_quickfix.fix import (
    dedupe,
    order_graph,
    order_key,
    read_drop_copy,
    sequence_gaps,
    split_messages,
)
from adapters.T58_aeron.contract import parse as replay_parse
from jobs.scenarios.harness import FIXTURES, Bundle, Comparator, rows

TENANT = "N"
B = "trading"


# ---------- effect → bundle table rows ----------
def _tables() -> tuple[dict, dict]:
    from graph import bundles
    onto = bundles.ontology(B)
    nodes, rels = {}, {}
    for m in onto.mappings("seed"):
        if m["type"] == "NODE":
            nodes[onto.label(m["node"])] = m["table"]
        else:
            r = onto.relationships[m["relationship"]]
            rels[(r["type"], onto.label(r["from"]["node"]), onto.label(r["to"]["node"]))] = m["table"]
    return nodes, rels


class Rows:
    """Rows per table, merged by node id or relationship sourceId (later values fill or override earlier ones)."""

    def __init__(self, run: str):
        self.run, self.data = run, {}
        self.node_t, self.rel_t = _tables()

    def node(self, label: str, rec: dict):
        t = self.node_t[label]
        cur = self.data.setdefault(t, {}).setdefault(rec["id"], {})
        cur.update({k: v for k, v in rec.items() if v is not None})
        cur["run"], cur["tenant"] = self.run, TENANT

    def rel(self, type_: str, frm: str, to: str, rec: dict):
        t = self.rel_t[(type_, frm, to)]
        cur = self.data.setdefault(t, {}).setdefault((rec["source"], rec["sourceId"]), {})
        cur.update({k: v for k, v in rec.items() if v is not None})
        cur["run"], cur["tenant"] = self.run, TENANT

    def effect(self, eff, **node_overrides):
        for n in eff.nodes:
            self.node(n["label"], {**n["key"], **n["props"], **node_overrides.get(n["key"]["id"], {})})
        for r in eff.rels:
            self.rel(r["type"], r["from"]["label"], r["to"]["label"],
                     {**r["key"], **r["props"], "fromId": r["from"]["key"]["id"], "toId": r["to"]["key"]["id"]})

    def tables(self) -> dict[str, list[dict]]:
        return {t: rows(B, t, [v for _, v in sorted(recs.items(), key=lambda kv: str(kv[0]))])
                for t, recs in sorted(self.data.items())}


def _env(source: str, sid: str, observed: str, effective: str, to: str | None = None, **extra) -> dict:
    return {"source": source, "sourceId": sid, "version": 1, "observedAt": observed, "effectiveFrom": effective,
            "effectiveTo": to, **extra}


# ---------- the drop copy, through T56, T57 and T58 ----------
def order_flow(fixtures: Path) -> dict:
    """Drop-copy reports (T56 framing and de-duplication), sequence gaps filled from the T58 replay stream, and the
    distinct reports the graph is built from (T57 scoped keys and chains in order_graph)."""
    reports, rejected = read_drop_copy((fixtures / "dropcopy.fix").read_bytes())
    _, replayed, _, _ = replay_parse((fixtures / "replay.aeron").read_bytes())
    gaps = []
    recovered = []
    for g in sequence_gaps(reports):
        got = [r for r in replayed if r["session"] == g["session"] and r["tradeDate"] == g["tradeDate"]
               and g["fromSeq"] <= r["seq"] <= g["toSeq"]]
        for r in got:
            recovered.append({**r, "recoveredFrom": "aeron-replay", "line": 100000 + r["line"]})
        after = min((r for r in reports if r["session"] == g["session"] and r["tradeDate"] == g["tradeDate"]
                     and r["seq"] > g["toSeq"]), key=lambda r: r["seq"])
        gaps.append({**g, "reconciled": len({r["seq"] for r in got}) == g["toSeq"] - g["fromSeq"] + 1,
                     "recoveredFrom": "aeron-replay" if got else None, "detectedAt": after["sendingTime"]})
    distinct, replays = dedupe(reports + recovered)
    return {"reports": reports, "rejected": rejected, "distinct": distinct, "replays": replays, "gaps": gaps}


def prepare(fixtures: Path, run: str) -> dict[str, list[dict]]:
    out = Rows(run)
    ref = yaml.safe_load((fixtures / "reference.yaml").read_text())
    obs, start = ref["observedAt"], ref["inForce"]
    acc_scope = {a["id"]: a.get("scope") for a in ref["accounts"]}

    # orders and executions
    flow = order_flow(fixtures)
    eff, _ = order_graph(flow["distinct"], run)
    acct_of = {}
    for r in eff.rels:
        if r["type"] == "FOR_ACCOUNT":
            acct_of[r["from"]["key"]["id"]] = r["to"]["key"]["id"]
    out.effect(eff, **{k: {"scope": acc_scope.get(a)} for k, a in acct_of.items() if acc_scope.get(a)})
    for g in flow["gaps"]:
        gid = f"{g['session']}|{g['tradeDate']}|{g['fromSeq']}-{g['toSeq']}"
        out.node("SequenceGap", {"id": gid, **_env("fix-drop-copy", gid, g["detectedAt"], g["detectedAt"]),
                                 "tradeDate": g["tradeDate"], "fromSeq": g["fromSeq"], "toSeq": g["toSeq"],
                                 "reconciled": g["reconciled"], "recoveredFrom": g["recoveredFrom"]})
        out.rel("IN_SESSION", "SequenceGap", "FixSession",
                {**_env("fix-drop-copy", gid, g["detectedAt"], g["detectedAt"]), "version": 1, "fromId": gid,
                 "toId": g["session"]})

    # reference data
    for p in ref["parties"]:
        out.node("Party", {"id": p["id"], "name": p["name"], "partyType": p["type"],
                           **_env("reference", p["id"], obs, start)})
        if p.get("sector"):
            out.rel("IN_SECTOR", "Party", "IndustrySector",
                    {**_env("reference", f"{p['id']}>{p['sector']}", obs, start), "fromId": p["id"],
                     "toId": p["sector"]})
    for a in ref["accounts"]:
        out.node("Account", {"id": a["id"], **_env("reference", a["id"], obs, start)})
        out.rel("HOLDS", "Party", "Account", {**_env("reference", f"{a['holder']}>{a['id']}", obs, start),
                                              "fromId": a["holder"], "toId": a["id"]})
    for o in ref["ownership"]:
        sid = f"{o['owner']}>{o['owned']}"
        out.rel("OWNS", "Party", "Party", {**_env("reference", sid, obs, o.get("from", start)), "fromId": o["owner"],
                                           "toId": o["owned"], "stakeBps": o["stakeBps"],
                                           "verifiedControl": o["verified"], "docId": o.get("doc"), "asOf": obs,
                                           "snapshotId": "TR-REF-20260601"})
    for s in ref["securities"]:
        out.node("Security", {"id": s["id"], **_env("reference", s["id"], obs, start)})
        if s.get("issuer"):
            out.rel("ISSUED_BY", "Security", "Party", {**_env("reference", f"{s['id']}>{s['issuer']}", obs, start),
                                                       "fromId": s["id"], "toId": s["issuer"]})
    for s in ref["sectors"]:
        out.node("IndustrySector", {"id": s["id"], "name": s["name"], "code": s["code"],
                                    **_env("reference", s["id"], obs, start)})
    for c in ref["sectorCorrelations"]:
        out.rel("SECTOR_CORRELATED", "IndustrySector", "IndustrySector",
                {**_env("reference", f"{c['a']}~{c['b']}", obs, start), "fromId": c["a"], "toId": c["b"],
                 "rhoBp": c["rhoBp"]})

    # settlement (S16)
    st = yaml.safe_load((fixtures / "settlement.yaml").read_text())
    for t in st["teams"]:
        out.node("Team", {"id": t["id"], "name": t["name"], **_env("settlement", t["id"], obs, start)})
    for i in st["instructions"]:
        e = _env("settlement", i["id"], max(obs, i["from"]), i["from"])
        out.node("SettlementInstruction", {"id": i["id"], "ssiRef": i["ref"], "custodianAccount": i["account"],
                                           "ssiVersion": i["version"], **e})
        out.rel("AT_CUSTODIAN", "SettlementInstruction", "Party",
                {**_env("settlement", f"{i['id']}>{i['custodian']}", max(obs, i["from"]), i["from"]), "fromId": i["id"],
                 "toId": i["custodian"]})
        out.rel("MAINTAINED_BY", "SettlementInstruction", "Team",
                {**_env("settlement", f"{i['id']}>{i['team']}", max(obs, i["from"]), i["from"]), "fromId": i["id"], "toId": i["team"]})
        if i.get("amends"):
            out.rel("AMENDS", "SettlementInstruction", "SettlementInstruction",
                    {**_env("settlement", f"{i['id']}>{i['amends']}", max(obs, i["from"]), i["from"]), "fromId": i["id"],
                     "toId": i["amends"]})
    for a in st["allocations"]:
        out.node("TradeAllocation", {"id": a["id"], "quantity": a["quantity"], "allocAccount": a["account"],
                                     "scope": a.get("scope"), **_env("settlement", a["id"], a["from"], a["from"])})
        out.rel("ALLOCATES", "TradeAllocation", "TradingOrder",
                {**_env("settlement", f"{a['id']}>order", a["from"], a["from"]), "fromId": a["id"],
                 "toId": order_key(a["session"], a["tradeDate"], a["clOrdId"])})
        out.rel("SETTLES_VIA", "TradeAllocation", "SettlementInstruction",
                {**_env("settlement", f"{a['id']}>{a['instruction']}", a["from"], a["from"]), "fromId": a["id"],
                 "toId": a["instruction"]})
    for f in st["fails"]:
        out.node("SettlementFail", {"id": f["id"], "reason": f["reason"], "feeMinor": f["feeMinor"],
                                    "currency": f["currency"], "settleDate": f["settleDate"], "scope": f.get("scope"),
                                    **_env("settlement", f["id"], f["from"], f["from"], f.get("to"))})
        out.rel("FAILED_ON", "SettlementFail", "TradeAllocation",
                {**_env("settlement", f"{f['id']}>{f['allocation']}", f["from"], f["from"], f.get("to")),
                 "fromId": f["id"], "toId": f["allocation"]})

    # pricing dependencies (S19), through T51
    pr = yaml.safe_load((fixtures / "pricing.yaml").read_text())
    val = read((fixtures / "valuation.csv").read_text())
    eff = dependency_effect(val, run, observed=pr["observedAt"], in_force=pr["bookedFrom"])
    booked = {t: v["from"] for t, v in pr.get("trades", {}).items()}
    book_scope = {b: v.get("scope") for b, v in pr.get("books", {}).items()}
    trade_book = {r["trade"]: r["book"] for r in val}
    for n in eff.nodes:
        if n["label"] == "BookedTrade" and n["key"]["id"] in booked:
            n["props"]["effectiveFrom"] = booked[n["key"]["id"]]
        scope = book_scope.get(n["key"]["id"]) if n["label"] == "TradingBook" else \
            book_scope.get(trade_book.get(n["key"]["id"])) if n["label"] == "BookedTrade" else None
        if scope:
            n["props"]["scope"] = scope
    for r in eff.rels:
        if r["type"] in ("BOOKED_IN", "PRICED_WITH") and r["from"]["key"]["id"] in booked:
            r["props"]["effectiveFrom"] = booked[r["from"]["key"]["id"]]
    out.effect(eff)

    # netting sets and exposure runs (S20), through T52; collateral from the collateral inventory
    ore = ore_build(*ore_parse((fixtures / "ore-run.txt").read_bytes()))
    for n in ore.effect.nodes:
        if n["label"] == "Party":
            continue  # counterparties come from reference data (names, sectors)
        n["props"]["scope"] = ref.get("nettingSetScopes", {}).get(n["key"]["id"]) if n["label"] == "NettingSet" \
            else None
    ore.effect.nodes = [n for n in ore.effect.nodes if n["label"] != "Party"]
    out.effect(ore.effect)
    for c in ref["collateral"]:
        out.rel("HOLDS_COLLATERAL", "NettingSet", "Security",
                {**_env("collateral", f"{c['nettingSet']}>{c['security']}", obs, start), "fromId": c["nettingSet"],
                 "toId": c["security"], "quantity": c["quantity"], "valueMinor": c["valueMinor"],
                 "currency": c["currency"]})
    return out.tables()


def _visible(scope: str, scopes: list[str]) -> bool:
    return scope in ("", *scopes)


def _in_force(r: dict, as_of: str) -> bool:
    return r["effectiveFrom"] <= as_of and (r["effectiveTo"] == "" or r["effectiveTo"] > as_of)


# ---------- S16 · Settlement failures ----------
def s16_graph(ctx, p: dict) -> dict:
    out = ctx.tool("tr_fail_common_cause", tenant=TENANT, failId=p["failId"], asOf=p["asOf"], scopes=p["scopes"])
    if not out:
        return {"visible": False}
    r = out[0]
    return {"visible": True, "cause": {"kind": r["causeKind"], "ids": sorted(r["causeIds"])},
            "fails": sorted(r["fails"]), "feesMinor": r["feesMinor"], "owners": sorted(r["owners"])}


def s16_baseline(t: dict, p: dict) -> dict:
    """Ticket-by-ticket handling: each open fail ticket names its instruction, allocation and custodian by ID; a
    ticket is grouped with others only on the exact same ID, and the owner is the team on that instruction. Ticket
    queues are access-controlled, so the persona's scopes apply."""
    a = p["asOf"]
    fails = {f["id"]: f for f in t["settlement_fails"] if _in_force(f, a) and _visible(f["scope"], p["scopes"])}
    f = fails.get(p["failId"])
    if f is None:
        return {"visible": False}
    on = {r["fromId"]: r["toId"] for r in t["rel_failed_on_settlement_fail_trade_allocation"]}
    via = {r["fromId"]: r["toId"] for r in t["rel_settles_via_trade_allocation_settlement_instruction"]}
    cust = {r["fromId"]: r["toId"] for r in t["rel_at_custodian_settlement_instruction_party"]}
    team = {r["fromId"]: r["toId"] for r in t["rel_maintained_by_settlement_instruction_team"]}
    kind = {"instruction-mismatch": "instruction", "allocation-mismatch": "allocation",
            "custodian-outage": "custodian"}.get(f["reason"])

    def cause_of(x):
        al = on[x["id"]]
        return {"instruction": via[al], "allocation": al, "custodian": cust[via[al]]}.get(kind, x["id"])

    group = sorted(g["id"] for g in fails.values() if g["reason"] == f["reason"] and cause_of(g) == cause_of(f))
    return {"visible": True, "cause": {"kind": kind, "ids": [cause_of(f)] if kind else []}, "fails": group,
            "feesMinor": sum(int(fails[g]["feeMinor"]) for g in group), "owners": [team[via[on[f["id"]]]]]}


# ---------- S17 · Market abuse triage ----------
def s17_graph(ctx, p: dict) -> dict:
    out = ctx.tool("tr_synchronized_orders", tenant=TENANT, orderKey=p["orderKey"], windowMs=p["windowMs"],
                   asOf=p["asOf"], scopes=p["scopes"])
    vis = ctx.tool("tr_order_timeline", tenant=TENANT, orderKey=p["orderKey"], asOf=p["asOf"], scopes=p["scopes"])
    if not vis:
        return {"visible": False}
    flagged = [{"counterOrder": r["counterOrder"], "counterAccount": r["counterAccount"], "matchId": r["matchId"],
                "gapMs": r["gapMs"]} for r in out if r["controllers"]]
    return {"visible": True, "flagged": sorted(flagged, key=lambda x: (x["counterOrder"], x["matchId"]))}


def s17_baseline(t: dict, p: dict) -> dict:
    """Pairwise rule over the drop copies: an opposite-side order of a different account, filled in the same venue
    trade, entered within the window. No ownership or control data; surveillance access rules apply the scopes."""
    from datetime import datetime
    a = p["asOf"]
    orders = {o["id"]: o for o in t["trading_orders"] if _in_force(o, a) and _visible(o["scope"], p["scopes"])}
    o = orders.get(p["orderKey"])
    if o is None:
        return {"visible": False}
    acct = {r["fromId"]: r["toId"] for r in t["rel_for_account_trading_order_account"]}
    ev_order = {r["fromId"]: r["toId"] for r in t["rel_reports_on_execution_event_trading_order"]}
    printed: dict[str, set] = {}
    for r in t["rel_printed_as_execution_event_venue_trade"]:
        printed.setdefault(r["toId"], set()).add(ev_order[r["fromId"]])

    def ms(x):
        return datetime.fromisoformat(x["effectiveFrom"]).timestamp() * 1000

    flagged = []
    for vt, members in printed.items():
        if o["id"] not in members:
            continue
        for k in members - {o["id"]}:
            c = orders.get(k)
            if c and c["side"] != o["side"] and acct[k] != acct[o["id"]] and abs(ms(o) - ms(c)) <= p["windowMs"]:
                flagged.append({"counterOrder": k, "counterAccount": acct[k], "matchId": vt.split("|")[0],
                                "gapMs": round(abs(ms(o) - ms(c)))})
    return {"visible": True, "flagged": sorted(flagged, key=lambda x: (x["counterOrder"], x["matchId"]))}


def s17_compare(cases: dict) -> dict:
    """README: 'Compare precision and case recall.' Over the adjudicated cases: flagged counter-orders that the
    truth confirms (precision) and confirmed ones found (recall)."""
    def score(which):
        tp = fp = fn = 0
        for c in cases.values():
            truth = {x["counterOrder"] for x in c["truth"].get("flagged", [])}
            got = {x["counterOrder"] for x in c[which].get("flagged", [])}
            tp, fp, fn = tp + len(got & truth), fp + len(got - truth), fn + len(truth - got)
        return {"flagged": tp + fp, "precision": round(tp / (tp + fp), 2) if tp + fp else None,
                "recall": round(tp / (tp + fn), 2) if tp + fn else None}
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------- S18 · Market incident reconstruction ----------
def s18_graph(ctx, p: dict) -> dict:
    out = ctx.tool("tr_order_timeline", tenant=TENANT, orderKey=p["orderKey"], asOf=p["asOf"], scopes=p["scopes"])
    if not out:
        return {"visible": False}
    r = out[0]
    fills = [[e["clOrdId"], e["execId"], e["lastQty"]] for e in r["events"] if e["execType"] == "trade"]
    seqs = [e["seq"] for e in r["events"]]
    # a session gap matters to this order when it falls inside the order's own message range
    gaps = [g for g in r["gaps"] if seqs and min(seqs) < g["fromSeq"] and g["toSeq"] < max(seqs)]
    return {"visible": True, "orders": sorted(r["orders"]),
            "timeline": [[e["seq"], e["clOrdId"], e["execType"]] for e in r["events"]], "fills": fills,
            "filledQty": sum(f[2] for f in fills),
            "gaps": [[g["session"], g["fromSeq"], g["toSeq"], g["reconciled"]] for g in gaps]}


def s18_baseline(t: dict, p: dict) -> dict:
    """Log search: grep the drop-copy log for the order's ClOrdID in tags 11, 41 or 526 and follow the IDs found, up
    to asOf by SendingTime. The log has no trade-date scoping, no replay de-duplication and no gap reconciliation.
    The persona's scopes are applied through the account the messages carry."""
    from adapters.T56_quickfix.fix import execution_report, parse_message
    msgs = [execution_report(parse_message(m)) for m in
            split_messages((FIXTURES / B / "dropcopy.fix").read_bytes())]
    acc_scope = {a["id"]: a.get("scope") or "" for a in
                 yaml.safe_load((FIXTURES / B / "reference.yaml").read_text())["accounts"]}
    session, _, cl = p["orderKey"].split("|")
    msgs = [m for m in msgs if m["session"] == session and m["sendingTime"] <= p["asOf"]]
    ids, found = {cl}, []
    while True:
        hit = [m for m in msgs if {m["clOrdId"], m["origClOrdId"], m["parentClOrdId"]} & ids]
        new = {m["clOrdId"] for m in hit} - ids
        if not new:
            break
        ids |= new
    found = sorted(hit, key=lambda m: (m["sendingTime"], m["seq"]))
    if not found or any(not _visible(acc_scope.get(m["account"], ""), p["scopes"]) for m in found):
        return {"visible": False}
    fills = [[m["clOrdId"], m["execId"], m["lastQty"]] for m in found if m["execType"] == "trade"]
    return {"visible": True, "orders": sorted({m["clOrdId"] for m in found}),
            "timeline": [[m["seq"], m["clOrdId"], m["execType"]] for m in found], "fills": fills,
            "filledQty": sum(f[2] for f in fills), "gaps": []}


def s18_compare(cases: dict) -> dict:
    """README: 'Compare time to complete reconstruction and missing fills against log search.' Missing fills: true
    fills a method did not return; extra fills: returned fills beyond the truth (replays counted twice, another
    day's fills)."""
    from collections import Counter

    def score(which):
        miss = extra = 0
        for c in cases.values():
            truth = Counter(tuple(f) for f in c["truth"].get("fills", []))
            got = Counter(tuple(f) for f in c[which].get("fills", []))
            miss += sum((truth - got).values())
            extra += sum((got - truth).values())
        return {"missingFills": miss, "extraFills": extra}
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------- S19 · Targeted repricing ----------
def _changed(trades: set[str], quote: str, rate: float) -> list[str]:
    """Call the existing pricing library (T51, QuantLib) on the pricing system's own inputs, before and after."""
    val = read((FIXTURES / B / "valuation.csv").read_text())
    if not trades:
        return []
    before, after = price(val, trades=trades), price(val, {quote: rate}, trades=trades)
    return sorted(t for t in trades if before[t] != after[t])


def s19_graph(ctx, p: dict) -> dict:
    out = ctx.tool("tr_repricing_candidates", tenant=TENANT, quoteId=p["quoteId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    trades = {r["trade"] for r in out}
    return {"rerun": sorted({r["book"] for r in out}),
            "fallback": sorted({r["book"] for r in out if r["reason"] == "fallback"}), "repriced": len(trades),
            "changed": _changed(trades, p["quoteId"], p["correctedRate"])}


def s19_baseline(t: dict, p: dict) -> dict:
    """Full repricing: every trade in force at asOf in every book the persona may see."""
    books = {b["id"] for b in t["trading_books"] if _in_force(b, p["asOf"]) and _visible(b["scope"], p["scopes"])}
    booked = {r["fromId"]: r["toId"] for r in t["rel_booked_in_booked_trade_trading_book"]
              if _in_force(r, p["asOf"])}
    trades = {x["id"] for x in t["booked_trades"] if _in_force(x, p["asOf"]) and _visible(x["scope"], p["scopes"])
              and booked.get(x["id"]) in books and x["productType"] == "fixed-rate-bond"}
    return {"rerun": sorted({booked[x] for x in trades}), "fallback": [], "repriced": len(trades),
            "changed": _changed(trades, p["quoteId"], p["correctedRate"])}


def s19_compare(cases: dict) -> dict:
    """README: 'Track compute hours and missed changed valuations against full repricing.' Compute is counted as
    trades repriced and books rerun; a miss is a truly changed valuation the method did not reprice."""
    def score(which):
        return {"booksRerun": sum(len(c[which]["rerun"]) for c in cases.values()),
                "tradesRepriced": sum(c[which]["repriced"] for c in cases.values()),
                "missedChangedValuations": sum(len(set(c["truth"]["changed"]) - set(c[which]["changed"]))
                                               for c in cases.values())}
    return {"graph": score("graph"), "baseline": score("baseline")}


# ---------- S20 · Counterparty wrong-way risk ----------
def s20_graph(ctx, p: dict) -> dict:
    out = ctx.tool("tr_wrong_way_collateral", tenant=TENANT, counterpartyId=p["counterpartyId"],
                   minRhoBp=p["minRhoBp"], asOf=p["asOf"], scopes=p["scopes"])
    if not out:
        return {"visible": False}
    return {"visible": True, "nettingSets": [
        {"id": r["nettingSet"], "legallyReviewed": r["legallyReviewed"], "runId": r["runId"], "epeMinor": r["epeMinor"],
         "flags": [{"collateral": c["collateral"], "issuer": c["issuer"], "commonControl": c["commonControl"],
                    "correlatedSector": c["correlatedSector"]}
                   for c in r["collateral"] if c["commonControl"] or c["correlatedSector"]]} for r in out]}


def s20_baseline(t: dict, p: dict) -> dict:
    """The exposure spreadsheet: netting sets per counterparty from the latest ORE export (whatever its date),
    collateral flagged when its issuer is the counterparty itself (exact ID) or shares its sector code exactly. No
    ownership hierarchy, no sector correlation. Access to restricted netting sets is enforced."""
    nss = {n["id"]: n for n in t["netting_sets"] if _visible(n["scope"], p["scopes"])}
    cp = p["counterpartyId"]
    mine = sorted(r["fromId"] for r in t["rel_with_counterparty_netting_set_party"] if r["toId"] == cp
                  and r["fromId"] in nss)
    if not mine:
        return {"visible": False}
    sector = {r["fromId"]: r["toId"] for r in t["rel_in_sector_party_industry_sector"]}
    issuer = {r["fromId"]: r["toId"] for r in t["tr_issued_by"]}
    runs = {r["id"]: r["asOfDate"] for r in t["exposure_runs"]}
    out = []
    for n in mine:
        exp = sorted((runs[r["toId"]], r["toId"], int(r["epeMinor"])) for r in t["rel_exposure_in_netting_set_exposure_run"]
                     if r["fromId"] == n)
        flags = []
        for c in sorted(r["toId"] for r in t["rel_holds_collateral_netting_set_security"] if r["fromId"] == n):
            iss = issuer.get(c)
            cc, cs = iss == cp, sector.get(iss) is not None and sector.get(iss) == sector.get(cp)
            if cc or cs:
                flags.append({"collateral": c, "issuer": iss, "commonControl": cc, "correlatedSector": cs})
        out.append({"id": n, "legallyReviewed": nss[n]["legallyReviewed"] == "true",
                    "runId": exp[-1][1] if exp else None, "epeMinor": exp[-1][2] if exp else None, "flags": flags})
    return {"visible": True, "nettingSets": out}


BUNDLE = Bundle(name=B, prepare=prepare)
COMPARATORS = {
    "S16": Comparator(
        "S16", graph=s16_graph, baseline=s16_baseline, required=["T56", "T57"],
        note="FIX drop copy through T56 (replays dropped) and T57 (scoped order keys) joins allocations to block "
             "orders; settlement YAML holds allocations, instruction versions and fails. The graph groups open fails "
             "by instruction lineage (AMENDS), so a fail on the amended instruction joins its group; exact-ID ticket "
             "handling splits it off. Resolution time and real fees are not simulated; fees are fixture values.",
        method={"graph": "tr_fail_common_cause: open fails sharing the instruction lineage, allocation lineage or "
                         "custodian, by reason; dated validity and scopes",
                "baseline": "ticket-by-ticket: group open tickets on the exact same instruction ID"}),
    "S17": Comparator(
        "S17", graph=s17_graph, baseline=s17_baseline, compare=s17_compare, required=["T56", "T57"],
        note="Two broker drop copies through T56/T57; fills of opposite orders meet in one venue trade (tag 527). "
             "The graph flags a counter-order only when both accounts' holders are under common verified control "
             "(OWNS verifiedControl, in force); a designated market maker (tag 529=5) trading with an unconnected "
             "account and an unverified ownership claim are not flagged; the pairwise rule flags them. Asynchronous "
             "processing and venue/strategy prioritization are not shown.",
        method={"graph": "tr_synchronized_orders: same venue trade, opposite side, entry within the window, holders "
                         "under common verified control (OWNS ≤3 hops)",
                "baseline": "pairwise rule: opposite side, same venue trade, different account, within the window"}),
    "S18": Comparator(
        "S18", graph=s18_graph, baseline=s18_baseline, compare=s18_compare, required=["T56", "T57", "T58"],
        note="The router drop copy loses seq 8 (a fill) and resends seq 5 (PossDup); T56 drops the replay, the T58 "
             "Aeron replay stream fills the gap, T57 resolves the replace/cancel chain and 526 parent links scoped by "
             "session and date. Log search double-counts the replay, misses the lost fill and mixes in the next "
             "day's reused ClOrdIDs. Time-to-reconstruct and matching latency are not measured on a fixture.",
        method={"graph": "tr_order_timeline: parent, children (526) and cancel/replace chains (41), distinct events "
                         "in transact-time order, sequence gaps and their reconciliation",
                "baseline": "log search: grep the drop copy for the ID in tags 11/41/526 and follow, up to asOf"}),
    "S19": Comparator(
        "S19", graph=s19_graph, baseline=s19_baseline, compare=s19_compare, required=["T51"],
        note="Valuation inputs in the T51 CSV build quote → curve → model → trade → book (spread curves BUILT_ON a "
             "base); the graph's candidates are repriced with QuantLib (T51) and compared with a full run. A book "
             "with a trade lacking a model is rerun in full (fallback), which catches the legacy 3Y bond. Compute is "
             "counted in trades repriced, not hours.",
        method={"graph": "tr_repricing_candidates: trades reached from the quote through curves (BUILT_ON ≤3) and "
                         "models, plus every trade of an incompletely covered book; QuantLib reprices them",
                "baseline": "full repricing: every visible trade in force, QuantLib"}),
    "S20": Comparator(
        "S20", graph=s20_graph, baseline=s20_baseline, required=["T52"],
        note="ORE portfolio, netting definitions and exposure runs through T52 (netting sets never merged, run IDs "
             "kept); collateral inventory, issuers, verified ownership and sector correlations from reference data. "
             "Common control and correlated sectors are separate flags. Sending flagged scenarios back to ORE for "
             "exposure calculation is not done.",
        method={"graph": "tr_wrong_way_collateral: per legally defined netting set, latest run at asOf, collateral "
                         "flagged for common verified control and for sector correlation separately",
                "baseline": "exposure spreadsheet: latest export, issuer = counterparty or same sector code"}),
}
