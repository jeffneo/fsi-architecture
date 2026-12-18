"""FIX tag=value parsing shared by the trading adapters (T56 QuickFIX, T57 QuickFIX/J) and the trading bundle loader.

Standard library only. A drop-copy file holds one FIX message per line, as QuickFIX's file log writes them. Fields
are separated by SOH (0x01); the documented '|' substitute is accepted and normalized to SOH before the BodyLength
(9) and CheckSum (10) are checked, so the checks run over the bytes a FIX engine would have sent.

What this parser covers: the standard header (8, 9, 35, 34, 49, 56, 52, 43, 122), the ExecutionReport (35=8) body
fields the trading adapters read (1, 11, 14, 17, 30, 31, 32, 37, 38, 39, 41, 54, 55, 60, 75, 150, 151, 526, 527,
529) and the trailer (10). The venue's trade match ID travels in SecondaryExecID (527): FIX 4.4's ExecutionReport has
no TrdMatchID (880 joined it in FIX 5.0), and QuickFIX/J's FIX 4.4 dictionary rejects it there. It is not a FIX engine: there is no session layer (logon, heartbeats, resend requests),
no repeating groups and no data dictionary validation; the live checks send the same messages through QuickFIX and
QuickFIX/J for that.
"""

from __future__ import annotations

SOH = b"\x01"

# ExecType (150) and OrdStatus (39) values (FIX 4.4)
EXEC_TYPES = {"0": "new", "4": "canceled", "5": "replaced", "8": "rejected", "F": "trade", "I": "status"}
SIDES = {"1": "buy", "2": "sell"}


class FixError(ValueError):
    pass


def split_messages(raw: bytes) -> list[bytes]:
    """One message per line; '|' is the documented printable substitute for SOH."""
    out = []
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith(b"#"):
            continue
        out.append(line.replace(b"|", SOH))
    return out


def checksum(data: bytes) -> str:
    return f"{sum(data) % 256:03d}"


def frame(fields: list[tuple[int | str, str]]) -> bytes:
    """Build a message from body fields (35 first): prepend 8 and 9, append 10. Used by fixture generators and live
    checks; the fixtures themselves are checked in as bytes."""
    body = b"".join(f"{t}={v}".encode() + SOH for t, v in fields)
    head = b"8=FIX.4.4" + SOH + f"9={len(body)}".encode() + SOH
    return head + body + f"10={checksum(head + body)}".encode() + SOH


def parse_message(msg: bytes) -> dict[str, str]:
    """Validate framing (BeginString first, BodyLength second, CheckSum last, both correct) and return tag → value.
    A tag repeated outside a repeating group is an error."""
    if not msg.endswith(SOH):
        raise FixError("message does not end with SOH")
    parts = msg[:-1].split(SOH)
    if len(parts) < 4 or not parts[0].startswith(b"8=") or not parts[1].startswith(b"9="):
        raise FixError("BeginString (8) and BodyLength (9) must be the first two fields")
    if not parts[-1].startswith(b"10="):
        raise FixError("CheckSum (10) must be the last field")
    body_start = len(parts[0]) + len(parts[1]) + 2
    trailer_at = len(msg) - len(parts[-1]) - 1
    declared = int(parts[1][2:])
    if declared != trailer_at - body_start:
        raise FixError(f"BodyLength {declared} != {trailer_at - body_start}")
    if parts[-1][3:].decode() != checksum(msg[:trailer_at]):
        raise FixError(f"CheckSum {parts[-1][3:].decode()} != {checksum(msg[:trailer_at])}")
    fields: dict[str, str] = {}
    for p in parts:
        tag, eq, val = p.partition(b"=")
        if not eq or not tag.isdigit():
            raise FixError(f"malformed field {p[:20]!r}")
        t = tag.decode()
        if t in fields:
            raise FixError(f"tag {t} repeated")
        fields[t] = val.decode()
    if fields.get("35") is None:
        raise FixError("MsgType (35) missing")
    return fields


def _qty(v: str | None) -> int | None:
    return None if v in (None, "") else int(float(v))


def price_minor(v: str | None, scale: int = 4) -> int | None:
    """Prices as integers in 1/10^scale units (minor units with four decimals), never floats."""
    if v in (None, ""):
        return None
    whole, _, frac = v.partition(".")
    frac = (frac + "0" * scale)[:scale]
    sign = -1 if whole.startswith("-") else 1
    return sign * (abs(int(whole or "0")) * 10**scale + int(frac or "0"))


def fix_time(v: str | None) -> str | None:
    """UTCTimestamp YYYYMMDD-HH:MM:SS[.sss] → ISO-8601 with milliseconds and Z."""
    if not v:
        return None
    d, _, t = v.partition("-")
    hms, _, ms = t.partition(".")
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}T{hms}.{(ms + '000')[:3]}Z"


def fix_date(v: str | None) -> str | None:
    return f"{v[:4]}-{v[4:6]}-{v[6:8]}" if v else None


def execution_report(f: dict[str, str]) -> dict:
    """The ExecutionReport fields the trading adapters read, typed. Session is SenderCompID->TargetCompID."""
    return {
        "session": f"{f.get('49')}->{f.get('56')}",
        "seq": int(f["34"]),
        "possDup": f.get("43") == "Y",
        "sendingTime": fix_time(f.get("52")),
        "account": f.get("1"),
        "clOrdId": f.get("11"),
        "origClOrdId": f.get("41"),
        "parentClOrdId": f.get("526"),
        "orderId": f.get("37"),
        "execId": f.get("17"),
        "execType": EXEC_TYPES.get(f.get("150", ""), f.get("150")),
        "ordStatus": f.get("39"),
        "symbol": f.get("55"),
        "side": SIDES.get(f.get("54", ""), f.get("54")),
        "orderQty": _qty(f.get("38")),
        "lastQty": _qty(f.get("32")),
        "lastPx": price_minor(f.get("31")),
        "leavesQty": _qty(f.get("151")),
        "cumQty": _qty(f.get("14")),
        "transactTime": fix_time(f.get("60")),
        "tradeDate": fix_date(f.get("75")) or (fix_date(f["52"][:8]) if f.get("52") else None),
        "venue": f.get("30"),
        "matchId": f.get("527"),
        "marketMaker": f.get("529") == "5",
    }


def read_drop_copy(raw: bytes) -> tuple[list[dict], list[dict]]:
    """Every line → (execution reports in file order, rejected lines with reasons). Non-8 messages are rejected as
    out of scope for a drop copy."""
    reports, rejected = [], []
    for i, m in enumerate(split_messages(raw), start=1):
        try:
            f = parse_message(m)
        except FixError as e:
            rejected.append({"line": i, "reason": str(e)})
            continue
        if f["35"] != "8":
            rejected.append({"line": i, "reason": f"MsgType {f['35']} is not an ExecutionReport"})
            continue
        r = execution_report(f)
        r["line"] = i
        reports.append(r)
    return reports, rejected


def dedupe(reports: list[dict]) -> tuple[list[dict], list[dict]]:
    """T56 edge: drop replayed messages. A report is a replay when its (session, trade date, ExecID) was already
    accepted, whether it came back with PossDupFlag=Y (a resend) or under a new MsgSeqNum after a sequence reset.
    A PossDup report whose original never arrived is kept: it fills a gap. Returns (distinct, replays)."""
    seen: set[tuple] = set()
    distinct, replays = [], []
    for r in reports:
        k = (r["session"], r["tradeDate"], r["execId"])
        if k in seen:
            replays.append({"line": r["line"], "session": r["session"], "seq": r["seq"], "execId": r["execId"],
                            "possDup": r["possDup"]})
            continue
        seen.add(k)
        distinct.append(r)
    return distinct, replays


def order_key(session: str, trade_date: str, cl_ord_id: str) -> str:
    """T57 edge: ClOrdID is unique only within a session and trade date."""
    return f"{session}|{trade_date}|{cl_ord_id}"


def resolve_chains(reports: list[dict]) -> tuple[dict[str, str | None], dict[str, str], list[dict]]:
    """Cancel/replace chains (tags 11/41) scoped by session and trade date.
    Returns (predecessor by order key, chain root by order key, unresolved links)."""
    pred: dict[str, str | None] = {}
    unresolved = []
    for r in reports:
        k = order_key(r["session"], r["tradeDate"], r["clOrdId"])
        if r.get("origClOrdId"):
            p = order_key(r["session"], r["tradeDate"], r["origClOrdId"])
            pred[k] = p
        else:
            pred.setdefault(k, None)
    for k, p in pred.items():
        if p is not None and p not in pred:
            unresolved.append({"orderKey": k, "missingPredecessor": p})
    root: dict[str, str] = {}
    for k in pred:
        cur, hops = k, 0
        while pred.get(cur) is not None and pred[cur] in pred and hops < 50:
            cur, hops = pred[cur], hops + 1
        root[k] = cur
    return pred, root, sorted(unresolved, key=lambda x: x["orderKey"])


def event_id(r: dict) -> str:
    """ExecID is unique only within a session and trade date, like ClOrdID."""
    return f"{r['session']}|{r['tradeDate']}|{r['execId']}"


def order_graph(reports: list[dict], run: str, tenant: str = "N", source: str = "fix-drop-copy"):
    """Distinct execution reports → trading-bundle upserts: FixSession, TradingOrder (scoped key), ExecutionEvent,
    Account, Security and VenueTrade nodes; ON_SESSION, FOR_ACCOUNT, TRADES, REPORTS_ON, PRINTED_AS, REPLACES (tag
    41) and CHILD_OF (tag 526, same session and trade date) relationships. Returns (Effect, unresolved links)."""
    from adapters.contract import Effect, node, rel

    def env(source_id, observed, effective):
        return {"source": source, "sourceId": source_id, "version": 1, "observedAt": observed,
                "effectiveFrom": effective, "run": run}

    def clean(d):
        return {k: v for k, v in d.items() if v is not None}

    pred, _, unresolved = resolve_chains(reports)
    eff = Effect()
    sessions: dict[str, list[dict]] = {}
    orders: dict[str, list[dict]] = {}
    for r in reports:
        sessions.setdefault(r["session"], []).append(r)
        orders.setdefault(order_key(r["session"], r["tradeDate"], r["clOrdId"]), []).append(r)
    for s, rs in sorted(sessions.items()):
        sender, _, target = s.partition("->")
        eff.nodes.append(node("FixSession", {"tenant": tenant, "id": s}, senderCompId=sender, targetCompId=target,
                              role="router-drop-copy" if any(r.get("parentClOrdId") for r in rs)
                              else "broker-drop-copy",
                              **env(s, max(r["sendingTime"] for r in rs), min(r["sendingTime"] for r in rs))))
    accounts = sorted({r["account"] for r in reports if r.get("account")})
    symbols = sorted({r["symbol"] for r in reports if r.get("symbol")})
    first_seen = min((r["transactTime"] for r in reports), default=None)
    last_seen = max((r["sendingTime"] for r in reports), default=None)
    for a in accounts:
        eff.nodes.append(node("Account", {"tenant": tenant, "id": a}, **env(a, last_seen, first_seen)))
    for s in symbols:
        eff.nodes.append(node("Security", {"tenant": tenant, "id": s}, **env(s, last_seen, first_seen)))
    trades: dict[str, dict] = {}
    for k, rs in sorted(orders.items()):
        f = min(rs, key=lambda r: (r["transactTime"], r["seq"]))
        okey = {"tenant": tenant, "id": k}
        eff.nodes.append(node("TradingOrder", okey, **clean({
            "clOrdId": f["clOrdId"], "tradeDate": f["tradeDate"], "side": f["side"], "symbol": f["symbol"],
            "orderQty": f["orderQty"], "marketMaker": any(r["marketMaker"] for r in rs),
            "firstSeq": min(r["seq"] for r in rs), **env(k, f["sendingTime"], f["transactTime"])})))
        eff.rels.append(rel("ON_SESSION", ("TradingOrder", okey), ("FixSession", {"tenant": tenant, "id": f["session"]}),
                            {"tenant": tenant, "source": source, "sourceId": k, "version": 1},
                            **{x: y for x, y in env(k, f["sendingTime"], f["transactTime"]).items()
                               if x not in ("source", "sourceId", "version")}))
        if f.get("account"):
            eff.rels.append(rel("FOR_ACCOUNT", ("TradingOrder", okey), ("Account", {"tenant": tenant, "id": f["account"]}),
                                {"tenant": tenant, "source": source, "sourceId": f"{k}>{f['account']}", "version": 1},
                                observedAt=f["sendingTime"], effectiveFrom=f["transactTime"], run=run))
        eff.rels.append(rel("TRADES", ("TradingOrder", okey), ("Security", {"tenant": tenant, "id": f["symbol"]}),
                            {"tenant": tenant, "source": source, "sourceId": f"{k}>{f['symbol']}", "version": 1},
                            observedAt=f["sendingTime"], effectiveFrom=f["transactTime"], run=run))
        p = pred.get(k)
        if p is not None and p in orders:
            eff.rels.append(rel("REPLACES", ("TradingOrder", okey), ("TradingOrder", {"tenant": tenant, "id": p}),
                                {"tenant": tenant, "source": source, "sourceId": f"{k}>{p}", "version": 1},
                                observedAt=f["sendingTime"], effectiveFrom=f["transactTime"], run=run))
        parent = next((r["parentClOrdId"] for r in rs if r.get("parentClOrdId")), None)
        if parent:
            pk = order_key(f["session"], f["tradeDate"], parent)
            if pk in orders:
                eff.rels.append(rel("CHILD_OF", ("TradingOrder", okey), ("TradingOrder", {"tenant": tenant, "id": pk}),
                                    {"tenant": tenant, "source": source, "sourceId": f"{k}^{pk}", "version": 1},
                                    observedAt=f["sendingTime"], effectiveFrom=f["transactTime"], run=run))
            else:
                unresolved.append({"orderKey": k, "missingParent": pk})
        for r in rs:
            eid = event_id(r)
            ekey = {"tenant": tenant, "id": eid}
            eff.nodes.append(node("ExecutionEvent", ekey, **clean({
                "execId": r["execId"], "execType": r["execType"], "seq": r["seq"],
                "transactTime": r["transactTime"], "lastQty": r["lastQty"] if r["execType"] == "trade" else None,
                "lastPx": r["lastPx"] if r["execType"] == "trade" else None, "cumQty": r["cumQty"],
                "leavesQty": r["leavesQty"], "venue": r["venue"], "recoveredFrom": r.get("recoveredFrom"),
                **env(eid, r["sendingTime"], r["transactTime"])})))
            eff.rels.append(rel("REPORTS_ON", ("ExecutionEvent", ekey), ("TradingOrder", okey),
                                {"tenant": tenant, "source": source, "sourceId": eid, "version": 1},
                                observedAt=r["sendingTime"], effectiveFrom=r["transactTime"], run=run))
            if r["execType"] == "trade" and r.get("matchId"):
                tid = f"{r['matchId']}|{r['venue']}|{r['tradeDate']}"
                t = trades.setdefault(tid, {"venue": r["venue"], "matchId": r["matchId"], "tradeDate": r["tradeDate"],
                                            "observedAt": r["sendingTime"], "effectiveFrom": r["transactTime"]})
                t["observedAt"] = max(t["observedAt"], r["sendingTime"])
                t["effectiveFrom"] = min(t["effectiveFrom"], r["transactTime"])
                eff.rels.append(rel("PRINTED_AS", ("ExecutionEvent", ekey), ("VenueTrade", {"tenant": tenant, "id": tid}),
                                    {"tenant": tenant, "source": source, "sourceId": f"{eid}>{tid}", "version": 1},
                                    observedAt=r["sendingTime"], effectiveFrom=r["transactTime"], run=run))
    for tid, t in sorted(trades.items()):
        eff.nodes.append(node("VenueTrade", {"tenant": tenant, "id": tid}, venue=t["venue"], matchId=t["matchId"],
                              tradeDate=t["tradeDate"], **env(tid, t["observedAt"], t["effectiveFrom"])))
    eff.nodes.sort(key=lambda n: (n["label"], n["key"]["id"]))
    eff.rels.sort(key=lambda r: (r["type"], r["key"]["sourceId"]))
    return eff, sorted(unresolved, key=lambda x: (x["orderKey"], str(x)))


def sequence_gaps(reports: list[dict]) -> list[dict]:
    """Missing MsgSeqNums per session and trade date, between the lowest and highest seen (replays included: a
    PossDup resend fills its own gap)."""
    seen: dict[tuple[str, str], set[int]] = {}
    for r in reports:
        seen.setdefault((r["session"], r["tradeDate"]), set()).add(r["seq"])
    gaps = []
    for (s, d), seqs in sorted(seen.items()):
        missing = sorted(set(range(min(seqs), max(seqs) + 1)) - seqs)
        run: list[int] = []
        for n in missing + [None]:
            if run and (n is None or n != run[-1] + 1):
                gaps.append({"session": s, "tradeDate": d, "fromSeq": run[0], "toSeq": run[-1]})
                run = []
            if n is not None:
                run.append(n)
    return gaps
