"""T70 Neo4j CDC: committed graph changes → a case-queue refresh feed with checkpoints and a resync plan (README T70).

Source: what `CALL db.cdc.query(<from>, [])` returns (Neo4j Enterprise change data capture), one change event per JSON
line exactly as the procedure returns it (id, txId, seq, metadata, event). Each read starts with one line
  {"read": {"database", "edition", "enrichment", "from", "earliest", "error"?}}
recording what the consumer knew when it read: the database's edition and txLogEnrichment, the change identifier it
read from (its checkpoint), db.cdc.earliest(), and the error the procedure raised, if any.

Normalized: one record per selected change: cursor (the stream position "<transaction ordinal>:<seq>"; the opaque
change identifier is kept as the outcome's checkpoint, because it is only meaningful to the database that issued it),
operation (create, update, delete), entityType, label (or relationship type), entityKey and version, plus the names
(never the values) of the properties that changed. Only the case-queue labels and types are selected; the rest are
counted and ignored. Keys come from the event's key-constraint keys when the database has them, otherwise from the
before/after state (tenant, id for nodes; tenant, source, sourceId, version for relationships), so a delete can still
be applied downstream.

Effect: operational only (None). The outcome is what the downstream case queue does: the entity keys to refresh, the
deletes to apply, the checkpoint to store after the batch, and whether a full resync is needed.

README acceptance ("Check edition and retention, checkpoint offsets and plan a full resync"): a read is refused unless
the database is Enterprise with txLogEnrichment FULL or DIFF; a checkpoint the database no longer accepts (the
procedure's Neo.ClientError.ChangeDataCapture.InvalidIdentifier: older than db.cdc.earliest() after log pruning, or
issued by another database) means changes, deletes included, may have been missed: the consumer must not skip ahead,
and the outcome carries the full-resync plan. A selected change with no derivable key is rejected, not guessed.

Live: the stack's own Neo4j Enterprise (cf-neo4j). The check creates a separate database cdct70 with txLogEnrichment
FULL (the neo4j database is never touched), applies the happy fixture's changes transaction by transaction, reads them
back with db.cdc.query from db.cdc.current() taken before the writes, runs the adapter on what the product returned and
drops the database. The version is read from dbms.components().
"""

from __future__ import annotations

import json
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
SELECT_LABELS = ("Account", "Case", "Device", "Party")      # the case queue's entities
SELECT_TYPES = ("CONFIRMED", "HOLDS", "USED")
NODE_KEY = ("tenant", "id")
REL_KEY = ("tenant", "source", "sourceId", "version")
OPS = {"c": "create", "u": "update", "d": "delete"}
EXPIRED = "Neo.ClientError.ChangeDataCapture.InvalidIdentifier"
RESYNC_PLAN = [
    "record db.cdc.current() as the new checkpoint before exporting anything",
    "export the selected labels and types (Account, Case, Device, Party; CONFIRMED, HOLDS, USED) from a consistent read",
    "replace the case queue's copy: keys missing from the export are deletes the consumer missed",
    "resume db.cdc.query from the recorded checkpoint; replayed changes are idempotent by entity key and version",
]
DB = "cdct70"


def _key_str(label: str, key: dict) -> str:
    return f"{label}(" + ",".join(f"{k}={key[k]}" for k in sorted(key)) + ")"


def _node_key(ev: dict) -> tuple[str, dict | None]:
    labels = sorted(set(ev.get("labels") or []) & set(SELECT_LABELS))
    label = labels[0] if labels else min(ev.get("labels") or ["?"])
    keys = (ev.get("keys") or {}).get(label) or []
    if keys:
        return label, dict(keys[0])
    st = (ev["state"].get("after") or ev["state"].get("before") or {}).get("properties", {})
    return label, ({k: st[k] for k in NODE_KEY} if all(k in st for k in NODE_KEY) else None)


def _rel_key(ev: dict) -> dict | None:
    if ev.get("keys"):
        return dict(ev["keys"][0])
    st = (ev["state"].get("after") or ev["state"].get("before") or {}).get("properties", {})
    return {k: st[k] for k in REL_KEY} if all(k in st for k in REL_KEY) else None


def _end_key(end: dict) -> str | None:
    labels = sorted(set(end.get("labels") or []) & set(SELECT_LABELS))
    if not labels:
        return None
    keys = (end.get("keys") or {}).get(labels[0]) or []
    return _key_str(labels[0], keys[0]) if keys else None


def parse(raw: bytes) -> list[dict]:
    """JSON lines → reads: [{"read": meta, "events": [change event, ...]}]."""
    reads: list[dict] = []
    for line in raw.decode().splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        if "read" in rec:
            reads.append({"read": rec["read"], "events": []})
        elif reads:
            reads[-1]["events"].append(rec)
        else:
            raise ValueError("a change event before any read header")
    return reads


def exchange(raw: bytes, case: str) -> Exchange:
    normalized, refresh, deletes, rejected, summaries = [], set(), set(), [], []
    checkpoint, resync = None, False
    tx_ordinal = 0
    for read in parse(raw):
        meta, events = read["read"], read["events"]
        summary = {"from": meta.get("from"), "events": len(events), "selected": 0, "ignored": 0}
        if meta.get("edition") != "enterprise" or meta.get("enrichment") not in ("FULL", "DIFF"):
            summary["status"] = "refused: change data capture needs Neo4j Enterprise with txLogEnrichment FULL or DIFF"
            resync = True
            summaries.append(summary)
            continue
        err = meta.get("error")
        if err:
            summary["status"] = (f"resync: checkpoint not accepted ({err['code']}): older than db.cdc.earliest() "
                                 "after log pruning, or issued by another database; changes may have been missed"
                                 if err["code"] == EXPIRED else f"failed: {err['code']}")
            resync = True
            summaries.append(summary)
            continue
        summary["status"] = "ok"
        last_tx = None
        for e in sorted(events, key=lambda x: (x["txId"], x["seq"])):
            if e["txId"] != last_tx:
                tx_ordinal, last_tx = tx_ordinal + 1, e["txId"]
            ev = e["event"]
            if ev["eventType"] == "n":
                label, key = _node_key(ev)
                selected = label in SELECT_LABELS
                ends = []
            else:
                label, key = ev["type"], _rel_key(ev)
                selected = label in SELECT_TYPES
                ends = [k for k in (_end_key(ev["start"]), _end_key(ev["end"])) if k]
            checkpoint = e["id"]
            if not selected:
                summary["ignored"] += 1
                continue
            summary["selected"] += 1
            if key is None:
                rejected.append({"cursor": f"{tx_ordinal}:{e['seq']}", "label": label,
                                 "reason": "no entity key: no key constraint and no tenant/id in the change state"})
                continue
            before = (ev["state"].get("before") or {}).get("properties", {})
            after = (ev["state"].get("after") or {}).get("properties", {})
            changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
            version = (after or before).get("version")
            rec = {"cursor": f"{tx_ordinal}:{e['seq']}", "operation": OPS[ev["operation"]],
                   "entityType": "node" if ev["eventType"] == "n" else "relationship", "label": label,
                   "entityKey": _key_str(label, key), "version": version, "changed": changed}
            normalized.append(rec)
            if rec["entityType"] == "node":
                (deletes if rec["operation"] == "delete" else refresh).add(rec["entityKey"])
            else:
                refresh.update(ends)
                if rec["operation"] == "delete":
                    deletes.add(rec["entityKey"])
        summaries.append(summary)
    refresh -= {k for k in deletes}
    outcome = {"reads": summaries, "refreshKeys": sorted(refresh), "deletes": sorted(deletes), "rejected": rejected,
               "checkpoint": checkpoint, "resyncRequired": resync, "resyncPlan": RESYNC_PLAN if resync else []}
    return Exchange(normalized=normalized, effect=None, outcome=outcome)


# ---------- live: replay the fixture's transactions into a scratch database and read them back ----------
def _labels(ls: list[str]) -> str:
    return ":".join(f"`{x}`" for x in ls)


def _statement(ev: dict) -> tuple[str, dict]:
    op = ev["operation"]
    if ev["eventType"] == "n":
        st = ev["state"]
        ls = (st.get("after") or st.get("before"))["labels"]
        _, key = _node_key(ev)
        if op == "c":
            return f"CREATE (n:{_labels(ls)}) SET n = $p", {"p": st["after"]["properties"]}
        if op == "u":
            return f"MATCH (n:{_labels(ls)} {{tenant: $k.tenant, id: $k.id}}) SET n = $p", \
                {"k": key, "p": st["after"]["properties"]}
        return f"MATCH (n:{_labels(ls)} {{tenant: $k.tenant, id: $k.id}}) DELETE n", {"k": key}
    key = _rel_key(ev)
    sel = "{tenant: $k.tenant, source: $k.source, sourceId: $k.sourceId, version: $k.version}"
    if op == "c":
        s, t = ev["start"], ev["end"]
        sk = next(iter(s["keys"].values()))[0] if s.get("keys") else None
        tk = next(iter(t["keys"].values()))[0] if t.get("keys") else None
        if sk is None or tk is None:
            raise ValueError("replay needs key-constraint keys on both relationship ends")
        return ((f"MATCH (a:{_labels(s['labels'])} {{tenant: $s.tenant, id: $s.id}}), "
                f"(b:{_labels(t['labels'])} {{tenant: $t.tenant, id: $t.id}}) CREATE (a)-[r:`{ev['type']}`]->(b) "
                f"SET r = $p"), {"s": sk, "t": tk, "p": ev["state"]["after"]["properties"]})
    if op == "u":
        return f"MATCH ()-[r:`{ev['type']}` {sel}]->() SET r = $p", {"k": key, "p": ev["state"]["after"]["properties"]}
    return f"MATCH ()-[r:`{ev['type']}` {sel}]->() DELETE r", {"k": key}


def replay(session, events: list[dict]) -> None:
    """Apply change events as writes, one transaction per source txId, in seq order (deletes of relationships come
    before their nodes' deletes, as the product reports them)."""
    by_tx: dict[int, list[dict]] = {}
    for e in events:
        by_tx.setdefault(e["txId"], []).append(e)
    for tx in sorted(by_tx):
        evs = sorted(by_tx[tx], key=lambda e: e["seq"])

        def work(t, evs=evs):
            for e in evs:
                q, params = _statement(e["event"])
                t.run(q, params).consume()
        session.execute_write(work)


SETUP = [f"CREATE CONSTRAINT t70_{lab.lower()}_key IF NOT EXISTS FOR (n:{lab}) REQUIRE (n.tenant, n.id) IS NODE KEY"
         for lab in SELECT_LABELS]


def capture(driver, events_or_cypher, setup=SETUP) -> tuple[str, list[dict], dict]:
    """Create the scratch database, apply changes (fixture events, or a list of Cypher transactions), read the change
    stream from the cursor taken before the writes, drop the database. Returns (version, events, read header)."""
    with driver.session(database="system") as s:
        comp = s.run("CALL dbms.components() YIELD name, versions, edition WHERE name = 'Neo4j Kernel' "
                     "RETURN versions[0] AS v, edition").single()
        s.run(f"DROP DATABASE {DB} IF EXISTS WAIT").consume()
        s.run(f"CREATE DATABASE {DB} OPTIONS {{txLogEnrichment: 'FULL'}} WAIT").consume()
        opts = s.run(f"SHOW DATABASE {DB} YIELD options RETURN options").single()["options"]
    try:
        with driver.session(database=DB) as s:
            for q in setup:
                s.run(q).consume()
            start = s.run("CALL db.cdc.current()").single()[0]
            earliest = s.run("CALL db.cdc.earliest()").single()[0]
            if events_or_cypher and isinstance(events_or_cypher[0], str):
                for q in events_or_cypher:
                    s.execute_write(lambda t, q=q: t.run(q).consume())
            else:
                replay(s, events_or_cypher)
            got = s.run("CALL db.cdc.query($c, [])", c=start).data()
    finally:
        with driver.session(database="system") as s:
            s.run(f"DROP DATABASE {DB} IF EXISTS WAIT").consume()
    header = {"database": DB, "edition": comp["edition"], "enrichment": opts.get("txLogEnrichment"), "from": start,
              "earliest": earliest}
    return comp["v"], json.loads(json.dumps(got, default=str)), header


def live_check(env) -> LiveResult:
    from neo4j import GraphDatabase

    from graph.connection import settings

    cfg = settings()
    events = parse((HERE / "fixtures/happy.cdc.jsonl").read_bytes())[0]["events"]
    with GraphDatabase.driver(cfg["uri"], auth=(cfg["user"], cfg["password"])) as drv:
        version, got, header = capture(drv, events)
    raw = "\n".join(json.dumps(x) for x in [{"read": header}, *got]).encode()
    return LiveResult(version=version, exchange=exchange(raw, "happy"),
                      detail={"database": DB, "edition": header["edition"], "enrichment": header["enrichment"],
                              "changeEvents": len(got), "droppedAfter": True})


CONTRACT = Contract(
    id="T70",
    source_format="Neo4j CDC change events as returned by db.cdc.query (JSON lines), with a read header per query",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.cdc.jsonl",
                "A graph correction in three transactions: case K1 is moved from account A2 to A1 (CONFIRMED deleted "
                "and recreated at version 2) and the party's name is corrected. The case queue gets the keys to "
                "refresh, the relationship delete to apply and the checkpoint to store; a Dataset change is not "
                "selected and is ignored."),
           Case("edge", "fixtures/edge.cdc.jsonl",
                "README acceptance: the consumer's stored checkpoint is refused by the product (InvalidIdentifier: "
                "pruned or foreign), so a full resync is planned rather than skipping ahead; a read against a "
                "database without change enrichment is refused; after the resync a Case delete with no key "
                "constraint is still keyed from its before-state, and a change with no derivable key is rejected. "
                "Log retention itself (db.cdc.earliest moving as logs are pruned) needs production log settings and "
                "is represented by the product's own error, not simulated.")],
    exchange=exchange,
    live=Live(kind="library", version="2026.11.0", check=live_check, compare="normalized",
              note="The pinned neo4j Python driver in-process against the stack's Neo4j Enterprise 2026.11.0 "
                   "(cf-neo4j): scratch database cdct70 with txLogEnrichment FULL, created and dropped by the check. "
                   "The outcome holds product-issued change identifiers, so only normalized records are compared."),
    activation="Enable txLogEnrichment (FULL or DIFF) on the source database (ALTER DATABASE ... SET OPTION "
               "txLogEnrichment 'FULL'; Enterprise only), add key constraints for the selected labels, then either "
               "run the Neo4j Connector for Kafka source with a CDC strategy and these selectors or poll "
               "db.cdc.query from the stored checkpoint; persist the outcome's checkpoint only after the batch is "
               "applied downstream.",
    upstream="Neo4j 2026.11.0 Enterprise (CDC, txLogEnrichment FULL)",
    license="Neo4j Enterprise: commercial licence (CDC is an Enterprise feature); Neo4j Python driver Apache-2.0",
)
