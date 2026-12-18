"""T27 Apache Camel: legacy ISO 20022 payment messages → canonical payment events, retries apart from reversals (README T27).

Source: ISO 20022 XML, pacs.008.001.08 (FIToFICstmrCdtTrf, a customer credit transfer) and pacs.004.001.09 (PmtRtr,
a payment return), in arrival order. The fixture wraps the Documents in a <T27Capture> element (a capture envelope,
not an ISO 20022 element) because one file holds a sequence of messages; the live route splits it.

Normalized ("messageId,endToEndId → JSON"): one record per message: index, messageType, msgId, endToEndId, txId,
originalMsgId, amountMinor, currency, debtorAccount, creditorAccount, createdAt, and its classification:
  payment   a new interbank transaction (TxId not seen before)
  retry     a technical resend: the same MsgId with the same content, or a new MsgId carrying the same TxId with the
            same amount, currency and accounts (a legacy gateway resubmitting after a timeout); counted, never posted
  reversal  a pacs.004 return of a posted transaction (OrgnlTxId and OrgnlEndToEndId match): an economic event
  held      a return whose original is unknown: kept for investigation, not applied
  rejected  fails validation (missing references or amount), a MsgId reused with different content, a TxId reused
            with a different amount or accounts, or a return larger than the original
Amounts become integer minor units through Decimal. The original references are kept on every record.

Effect (core): one Payment per posted transaction (id and sourceId = TxId, eventId = MsgId, type payment.posted,
version 1) with Account nodes and SENT/TO; a reversal is version 2 of the same payment (type payment.reversed,
eventId = the return's MsgId, amountMinor = the returned amount) that SUPERSEDES version 1. Retries add nothing.

README acceptance ("Separate technical retries from economic reversals"): a resubmission with a new MsgId but the same
TxId and content is a retry; the same EndToEndId with a new TxId is a separate payment (end-to-end references are
the originator's and are not unique); a conflicting reuse of a TxId is rejected; a return is a reversal only when it
names a posted original.

Live: the happy fixture goes through a real Apache Camel 4.24.0 route (Camel JBang, YAML DSL): file → split by XPath
→ one file per message plus a JSON record of the references Camel extracted. The adapter reads the messages Camel
wrote, in split order, and must give expected/happy.json; Camel's own extracted MsgIds must agree with the adapter's.
"""

from __future__ import annotations

import json
import time
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t27"
TENANT = "N"
SOURCE = "iso20022"
DIGITS = {"USD": 2, "EUR": 2, "GBP": 2, "JPY": 0}


def _t(el, path: str) -> str | None:
    """Text at a /-separated local-name path below el (namespaces ignored), or None."""
    cur = [el]
    for part in path.split("/"):
        cur = [c for x in cur for c in x if c.tag.rsplit("}", 1)[-1] == part]
    return cur[0].text.strip() if cur and cur[0].text else None


def _el(el, path: str):
    cur = [el]
    for part in path.split("/"):
        cur = [c for x in cur for c in x if c.tag.rsplit("}", 1)[-1] == part]
    return cur[0] if cur else None


def _minor(el) -> tuple[int | None, str | None]:
    if el is None or el.text is None:
        return None, None
    ccy = el.get("Ccy")
    try:
        v = Decimal(el.text.strip()).scaleb(DIGITS.get(ccy, -99))
    except InvalidOperation:
        return None, ccy
    return (int(v) if ccy in DIGITS and v == v.to_integral_value() else None), ccy


def documents(raw: bytes) -> list:
    root = ET.fromstring(raw)
    if root.tag.rsplit("}", 1)[-1] == "Document":
        return [root]
    return [d for d in root if d.tag.rsplit("}", 1)[-1] == "Document"]


def read(doc, index: int) -> dict:
    ns = doc.tag[1:].split("}")[0] if doc.tag.startswith("{") else ""
    mtype = ns.rsplit(":", 1)[-1].rsplit(".", 2)[0]  # pacs.008.001.08 -> pacs.008
    body = doc[0]
    if mtype == "pacs.008":
        tx = _el(body, "CdtTrfTxInf")
        amt, ccy = _minor(_el(tx, "IntrBkSttlmAmt")) if tx is not None else (None, None)
        return {"index": index, "messageType": mtype, "msgId": _t(body, "GrpHdr/MsgId"),
                "endToEndId": _t(tx, "PmtId/EndToEndId") if tx is not None else None,
                "txId": _t(tx, "PmtId/TxId") if tx is not None else None, "originalMsgId": None,
                "amountMinor": amt, "currency": ccy,
                "debtorAccount": _t(tx, "DbtrAcct/Id/Othr/Id") if tx is not None else None,
                "creditorAccount": _t(tx, "CdtrAcct/Id/Othr/Id") if tx is not None else None,
                "createdAt": _t(body, "GrpHdr/CreDtTm"),
                "_settled": _t(tx, "IntrBkSttlmDt") if tx is not None else None, "_reason": None}
    if mtype == "pacs.004":
        tx = _el(body, "TxInf")
        amt, ccy = _minor(_el(tx, "RtrdIntrBkSttlmAmt")) if tx is not None else (None, None)
        return {"index": index, "messageType": mtype, "msgId": _t(body, "GrpHdr/MsgId"),
                "endToEndId": _t(tx, "OrgnlEndToEndId") if tx is not None else None,
                "txId": _t(tx, "OrgnlTxId") if tx is not None else None,
                "originalMsgId": _t(tx, "OrgnlGrpInf/OrgnlMsgId") if tx is not None else None,
                "amountMinor": amt, "currency": ccy, "debtorAccount": None, "creditorAccount": None,
                "createdAt": _t(body, "GrpHdr/CreDtTm"),
                "_settled": _t(tx, "IntrBkSttlmDt") if tx is not None else None,
                "_reason": _t(tx, "RtrRsnInf/Rsn/Cd") if tx is not None else None}
    raise ValueError(f"unsupported message {ns!r}")


def classify(msgs: list[dict]) -> tuple[list[dict], dict, dict]:
    by_msg: dict[str, tuple] = {}
    posted: dict[str, dict] = {}
    reversed_: dict[str, dict] = {}
    outcome = {"retries": [], "reversals": [], "held": [], "rejected": []}

    def fp(m):
        return (m["messageType"], m["endToEndId"], m["txId"], m["originalMsgId"], m["amountMinor"], m["currency"],
                m["debtorAccount"], m["creditorAccount"])

    for m in msgs:
        need = ["msgId", "endToEndId", "txId", "amountMinor", "currency", "createdAt", "_settled"]
        if m["messageType"] == "pacs.008":
            need += ["debtorAccount", "creditorAccount"]
        missing = [k.lstrip("_") for k in need if m[k] is None]
        if missing:
            m["classification"] = "rejected"
            outcome["rejected"].append({"index": m["index"], "msgId": m["msgId"],
                                        "reason": f"fails validation: missing {missing}"})
            continue
        if m["msgId"] in by_msg:
            if by_msg[m["msgId"]] == fp(m):
                m["classification"] = "retry"
                outcome["retries"].append({"index": m["index"], "msgId": m["msgId"], "of": m["msgId"],
                                           "reason": "same MsgId, same content: technical resend"})
            else:
                m["classification"] = "rejected"
                outcome["rejected"].append({"index": m["index"], "msgId": m["msgId"],
                                            "reason": "MsgId reused with different content"})
            continue
        by_msg[m["msgId"]] = fp(m)
        if m["messageType"] == "pacs.008":
            prior = posted.get(m["txId"])
            if prior is None:
                m["classification"] = "payment"
                posted[m["txId"]] = m
            elif fp(prior)[1:] == fp(m)[1:]:
                m["classification"] = "retry"
                outcome["retries"].append({"index": m["index"], "msgId": m["msgId"], "of": prior["msgId"],
                                           "reason": "new MsgId, same TxId and content: legacy resubmission"})
            else:
                m["classification"] = "rejected"
                outcome["rejected"].append({"index": m["index"], "msgId": m["msgId"],
                                            "reason": f"TxId {m['txId']} already posted with a different amount or "
                                                      "accounts"})
            continue
        orig = posted.get(m["txId"])
        if orig is None or orig["endToEndId"] != m["endToEndId"]:
            m["classification"] = "held"
            outcome["held"].append({"index": m["index"], "msgId": m["msgId"], "originalTxId": m["txId"],
                                    "reason": "return of an unknown original: kept for investigation"})
        elif m["txId"] in reversed_:
            m["classification"] = "rejected"
            outcome["rejected"].append({"index": m["index"], "msgId": m["msgId"],
                                        "reason": "a second return of an already returned transaction"})
        elif m["amountMinor"] > orig["amountMinor"] or m["currency"] != orig["currency"]:
            m["classification"] = "rejected"
            outcome["rejected"].append({"index": m["index"], "msgId": m["msgId"],
                                        "reason": "returned amount exceeds the original"})
        else:
            m["classification"] = "reversal"
            reversed_[m["txId"]] = m
            outcome["reversals"].append({"index": m["index"], "msgId": m["msgId"], "txId": m["txId"],
                                         "returnedMinor": m["amountMinor"], "reason": m["_reason"]})
    return msgs, posted, {**outcome, "reversed": reversed_}


def _ts(s: str) -> str:
    return s.replace("+00:00", "Z")


def exchange(raw: bytes, case: str) -> Exchange:
    msgs = [read(d, i) for i, d in enumerate(documents(raw))]
    msgs, posted, oc = classify(msgs)
    reversed_ = oc.pop("reversed")
    eff = Effect()
    accounts: dict[str, str] = {}
    for p in sorted(posted.values(), key=lambda p: p["txId"]):
        for a in (p["debtorAccount"], p["creditorAccount"]):
            accounts[a] = min(accounts.get(a, p["createdAt"]), p["createdAt"])
    for a, at in sorted(accounts.items()):
        eff.nodes.append(node("Account", {"tenant": TENANT, "id": a}, source=SOURCE, sourceId=a, version=1,
                              observedAt=_ts(at), effectiveFrom=_ts(at), run=RUN))
    for p in sorted(posted.values(), key=lambda p: p["txId"]):
        k1 = {"tenant": TENANT, "source": SOURCE, "sourceId": p["txId"], "version": 1}
        eff.nodes.append(node("Payment", k1, id=p["txId"], eventId=p["msgId"], type="payment.posted",
                              amountMinor=p["amountMinor"], currency=p["currency"], observedAt=_ts(p["createdAt"]),
                              effectiveFrom=f"{p['_settled']}T00:00:00Z", run=RUN))
        eff.rels.append(rel("SENT", ("Account", {"tenant": TENANT, "id": p["debtorAccount"]}), ("Payment", k1),
                            {"tenant": TENANT, "source": SOURCE, "sourceId": f"{p['txId']}:sent", "version": 1},
                            observedAt=_ts(p["createdAt"]), effectiveFrom=f"{p['_settled']}T00:00:00Z", run=RUN))
        eff.rels.append(rel("TO", ("Payment", k1), ("Account", {"tenant": TENANT, "id": p["creditorAccount"]}),
                            {"tenant": TENANT, "source": SOURCE, "sourceId": f"{p['txId']}:to", "version": 1},
                            observedAt=_ts(p["createdAt"]), effectiveFrom=f"{p['_settled']}T00:00:00Z", run=RUN))
        r = reversed_.get(p["txId"])
        if r:
            k2 = {**k1, "version": 2}
            eff.nodes.append(node("Payment", k2, id=p["txId"], eventId=r["msgId"], type="payment.reversed",
                                  amountMinor=r["amountMinor"], currency=r["currency"],
                                  observedAt=_ts(r["createdAt"]), effectiveFrom=f"{r['_settled']}T00:00:00Z",
                                  run=RUN))
            eff.rels.append(rel("SUPERSEDES", ("Payment", k2), ("Payment", k1),
                                {"tenant": TENANT, "source": SOURCE, "sourceId": f"{p['txId']}:v2>v1", "version": 1},
                                observedAt=_ts(r["createdAt"]), effectiveFrom=f"{r['_settled']}T00:00:00Z", run=RUN))
    normalized = [{k: v for k, v in m.items() if not k.startswith("_")} for m in msgs]
    outcome = {"messages": len(msgs), "payments": sorted(posted), **oc}
    return Exchange(normalized=normalized, effect=eff if eff.nodes else None, outcome=outcome)


def live_check(env) -> LiveResult:
    inbox, out = HERE / "live/in", HERE / "live/out"
    for d in (inbox, out):  # bind-mounted: empty them in place (a recreated directory is not the mounted one)
        d.mkdir(exist_ok=True)
        for f in d.iterdir():
            f.unlink()
    fixture = (HERE / "fixtures/happy.pacs.xml").read_bytes()
    want = len(documents(fixture))
    (inbox / "happy.xml").write_bytes(fixture)

    def done():
        js = sorted(out.glob("*.json"))
        return js if len(js) >= want and len(list(out.glob("*.xml"))) >= want else None

    env.wait_for(done, 120)
    time.sleep(1)  # let the last file finish writing
    idx = sorted(int(p.stem) for p in out.glob("*.xml"))
    docs = [(out / f"{i}.xml").read_text() for i in idx]
    headers = [json.loads((out / f"{i}.json").read_text()) for i in idx]
    raw = ("<T27Capture>" + "".join(d.split("?>", 1)[-1] for d in docs) + "</T27Capture>").encode()
    ex = exchange(raw, "happy")
    camel_ids = [h["msgId"] for h in headers]
    if camel_ids != [m["msgId"] for m in ex.normalized]:
        raise RuntimeError(f"Camel extracted MsgIds {camel_ids}, the adapter read {[m['msgId'] for m in ex.normalized]}")
    return LiveResult(version=headers[0]["camelVersion"], exchange=ex,
                      detail={"messagesSplit": len(docs), "camelHeaders": headers})


CONTRACT = Contract(
    id="T27",
    source_format="ISO 20022 XML: pacs.008.001.08 credit transfers and pacs.004.001.09 returns (capture envelope)",
    ontology="core",
    cases=[Case("happy", "fixtures/happy.pacs.xml",
                "Two credit transfers post; an identical resend of the first (same MsgId) is a technical retry and "
                "posts nothing; a pacs.004 return of the second is an economic reversal: version 2 of that payment, "
                "type payment.reversed, superseding version 1, with the original references kept."),
           Case("edge", "fixtures/edge.pacs.xml",
                "README acceptance: a resubmission with a new MsgId but the same TxId and content is a retry, not a "
                "second payment; the same EndToEndId on a new TxId is a separate payment; the TxId reused with a "
                "different amount is rejected; a return of a posted payment is a reversal, a return of an unknown "
                "original is held; a message without EndToEndId fails validation. Duplicate detection across "
                "restarts (a persistent idempotent repository) belongs to the deployment.")],
    exchange=exchange,
    live=Live(kind="service", version="4.24.0", check=live_check, compose="live/compose.yml",
              note="apache/camel-jbang:4.24.0 (multi-arch), YAML route: file → XPath split → per-message XML and "
                   "JSON headers; version from ${camelContext.version}"),
    activation="Deploy the route with the legacy gateway's inbound endpoint (file, JMS or MQ) instead of ./in and a "
               "Kafka producer (camel-kafka) instead of ./out; run the adapter as the route's processor, or on the "
               "topic, with a persistent idempotent repository keyed by MsgId.",
    upstream="Apache Camel 4.24.0; ISO 20022 pacs.008.001.08, pacs.004.001.09",
    license="Apache-2.0",
)
