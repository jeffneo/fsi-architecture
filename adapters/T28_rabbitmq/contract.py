"""T28 RabbitMQ: merchant change events over AMQP → deduplicated settlement-token links (README T28).

Source: AMQP deliveries as the RabbitMQ management HTTP API returns them (POST /api/queues/{vhost}/{queue}/get): one
object per delivery with payload (a JSON merchant change: merchant, payoutToken, eventId, changedAt), redelivered,
exchange, routing_key and AMQP properties (message_id = eventId).

Normalized: one record per delivery: merchant, payoutToken, eventId, changedAt, redelivered.
Effect (payments bundle): Merchant and SettlementToken nodes and one SETTLES_TO per eventId, keyed (tenant, "amqp",
eventId, 1). The consumer commits the MERGE before it acknowledges the delivery, so a redelivery after a crash merges
into the same relationship instead of creating a second one.
Outcome: deliveries, commits, duplicates suppressed, and review candidates: a merchant newly paid out to a token another
merchant already uses (README: "Expose repeat merchant fraud"). One review per (merchant, token), however often the
event is delivered.

Edge (README acceptance: "Simulate a crash after commit and before acknowledgment"): the consumer commits event
T28-EV-12, crashes before the ack, and the broker redelivers it (redelivered=true). It must be committed once and
raise one review, not two. Applying the effect twice (verify --apply) shows the MERGE is idempotent in Neo4j.

Live (service): a real RabbitMQ 4.1.4 broker with the management plugin. The happy deliveries are published to a
durable queue and read back through the management API; the adapter runs on what the broker returns. The live check
then repeats the crash: it publishes again, takes the messages with reject_requeue_true (commit done, ack lost), takes
them again (now redelivered=true) and checks that both deliveries together give the same graph effect.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t28"
TENANT = "N"
QUEUE = "cf.merchant.changes"


def _payload(d: dict) -> dict:
    raw = d["payload"]
    if d.get("payload_encoding") == "base64":
        raw = base64.b64decode(raw).decode()
    return json.loads(raw)


def parse(raw: bytes) -> list[dict]:
    """Management API get response (a JSON array of deliveries, in delivery order) → normalized deliveries."""
    out = []
    for d in json.loads(raw):
        p = _payload(d)
        msg_id = (d.get("properties") or {}).get("message_id")
        if msg_id and msg_id != p["eventId"]:
            raise ValueError(f"message_id {msg_id} does not match payload eventId {p['eventId']}")
        out.append({"merchant": p["merchant"], "payoutToken": p["payoutToken"], "eventId": p["eventId"],
                    "changedAt": p["changedAt"], "redelivered": bool(d.get("redelivered"))})
    return out


def consume(deliveries: list[dict]) -> tuple[list[dict], dict]:
    """The consumer: commit each event once (deduplicated by eventId), then acknowledge. Returns the committed events
    in commit order and the operator's view."""
    committed, seen, dups, reviews = [], set(), [], []
    holders: dict[str, list[str]] = {}
    for d in deliveries:
        if d["eventId"] in seen:
            dups.append(d["eventId"])
            continue
        seen.add(d["eventId"])
        committed.append(d)
        others = sorted(m for m in holders.get(d["payoutToken"], []) if m != d["merchant"])
        if others and not any(r["merchant"] == d["merchant"] and r["token"] == d["payoutToken"] for r in reviews):
            reviews.append({"merchant": d["merchant"], "token": d["payoutToken"], "sharedWith": others,
                            "eventId": d["eventId"]})
        holders.setdefault(d["payoutToken"], [])
        if d["merchant"] not in holders[d["payoutToken"]]:
            holders[d["payoutToken"]].append(d["merchant"])
    outcome = {"deliveries": len(deliveries), "redelivered": sum(d["redelivered"] for d in deliveries),
               "committed": len(committed), "duplicatesSuppressed": sorted(dups),
               "reviews": sorted(reviews, key=lambda r: (r["merchant"], r["token"]))}
    return committed, outcome


def effect(committed: list[dict], run: str = RUN) -> Effect:
    eff = Effect()
    first: dict[tuple[str, str], dict] = {}
    for d in committed:
        for label, nid in (("Merchant", d["merchant"]), ("SettlementToken", d["payoutToken"])):
            if (label, nid) not in first or d["changedAt"] < first[(label, nid)]["changedAt"]:
                first[(label, nid)] = d
    for (label, nid), d in sorted(first.items()):
        eff.nodes.append(node(label, {"tenant": TENANT, "id": nid}, source="amqp", sourceId=nid, version=1,
                              observedAt=d["changedAt"], effectiveFrom=d["changedAt"], run=run))
    for d in sorted(committed, key=lambda x: x["eventId"]):
        eff.rels.append(rel("SETTLES_TO", ("Merchant", {"tenant": TENANT, "id": d["merchant"]}),
                            ("SettlementToken", {"tenant": TENANT, "id": d["payoutToken"]}),
                            {"tenant": TENANT, "source": "amqp", "sourceId": d["eventId"], "version": 1},
                            eventId=d["eventId"], observedAt=d["changedAt"], effectiveFrom=d["changedAt"], run=run))
    return eff


def exchange(raw: bytes, case: str) -> Exchange:
    deliveries = parse(raw)
    committed, outcome = consume(deliveries)
    normalized = sorted(deliveries, key=lambda d: (d["eventId"], d["redelivered"]))
    return Exchange(normalized=normalized, effect=effect(committed), outcome=outcome)


def live_check(env) -> LiveResult:
    port = env.port("rabbitmq", 15672)
    auth = {"Authorization": "Basic " + base64.b64encode(b"cf-live:cf-live-dummy").decode()}
    base = f"http://127.0.0.1:{port}/api"

    def call(method, path, body=None):
        status, out = env.http(method, base + path, body, headers=auth)
        if status >= 300:
            raise RuntimeError(f"{method} {path}: HTTP {status} {out[:300]!r}")
        return json.loads(out) if out else None

    env.wait_for(lambda: call("GET", "/overview"), 90, 2)
    version = call("GET", "/overview")["rabbitmq_version"]
    call("PUT", f"/queues/%2F/{QUEUE}", {"durable": True})
    fixture = json.loads((HERE / "fixtures/happy.amqp.json").read_bytes())

    def publish():
        for d in fixture:
            r = call("POST", "/exchanges/%2F/amq.default/publish",
                     {"properties": d["properties"], "routing_key": QUEUE, "payload": d["payload"],
                      "payload_encoding": d["payload_encoding"]})
            if not r.get("routed"):
                raise RuntimeError(f"broker did not route {d['properties'].get('message_id')}")

    def take(ackmode):
        return call("POST", f"/queues/%2F/{QUEUE}/get",
                    {"count": len(fixture), "ackmode": ackmode, "encoding": "auto"})

    publish()
    got = take("ack_requeue_false")  # publishing through the API is synchronous: every message is queued
    if len(got) != len(fixture):
        raise RuntimeError(f"published {len(fixture)} messages, the broker returned {len(got)}")
    result = exchange(json.dumps(got).encode(), "happy")
    # crash after commit, before ack: take without acknowledging (requeued), then again
    publish()
    first = take("reject_requeue_true")
    second = take("ack_requeue_false")
    replay = exchange(json.dumps(first + second).encode(), "replay")
    if not all(d["redelivered"] for d in second) or replay.effect.to_json() != result.effect.to_json():
        raise RuntimeError("redelivery after a lost ack changed the graph effect or was not flagged redelivered")
    return LiveResult(version=version, exchange=result,
                      detail={"queue": QUEUE, "delivered": len(got), "crashReplay": {
                          "firstDeliveries": len(first), "redeliveries": len(second),
                          "duplicatesSuppressed": replay.outcome["duplicatesSuppressed"],
                          "reviews": len(replay.outcome["reviews"])}})


CONTRACT = Contract(
    id="T28",
    source_format="AMQP 0-9-1 deliveries as JSON from the RabbitMQ management API (queue get), JSON payloads",
    ontology="payments",
    cases=[Case("happy", "fixtures/happy.amqp.json",
                "Four merchant change events: three merchants paid out to tokens, one token change; the third "
                "merchant reuses the first one's token and raises one review candidate."),
           Case("edge", "fixtures/edge.amqp.json",
                "README acceptance: a crash after commit and before acknowledgment. T28-EV-12 is delivered, committed, "
                "not acked, and redelivered (redelivered=true): it is committed once, raises one review, and the "
                "SETTLES_TO relationship merges on its eventId. The process crash itself is simulated by the live "
                "check against the broker (reject with requeue), not by killing a JVM consumer.")],
    exchange=exchange,
    live=Live(kind="service", version="4.1.4", check=live_check, compose="live/compose.yml",
              note="rabbitmq:4.1.4-management; publish and get through the management HTTP API; crash replay with "
                   "reject_requeue_true"),
    activation="Bind a durable queue to the merchant change exchange; run the consumer on its deliveries (AMQP "
               "basic.consume, or the management API for inspection); commit the MERGE in Neo4j, then basic.ack.",
    upstream="RabbitMQ 4.1.4 (AMQP 0-9-1, management plugin HTTP API)",
    license="MPL-2.0",
)
