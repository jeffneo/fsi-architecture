"""T76 Elasticsearch: search hits over narrative records → Document upserts that carry their ACL (README T76).

Source: Elasticsearch REST responses, captured one per line (JSON lines) with the time the adapter read them:
  {"at": "<RFC 3339>", "api": "_search" | "_bulk", "response": <the response body exactly as Elasticsearch returns it>}
A _search response is read from hits.hits[] (_index, _id, _version, _source.partyId/offset/acl/published); a _bulk
response from items[].delete (_id, _version, result).
Normalized: one record per hit or bulk delete item: docId, version, op, result, partyId, offset, acl.
Effect (core): one Document per document ID in its latest state: scope from the ACL, version from Elasticsearch's
_version, effectiveTo set when the document was deleted. Party mentions stay in the outcome (partyIds): the hit only
names a party ID, and a Party node needs a verified name and type the search index does not hold.
README acceptance ("Propagate ACL revisions and deleted document IDs"): a newer _version whose ACL differs revises
the Document's scope; a bulk delete closes the Document (effectiveTo) so retrieval stops returning it; an ACL that does
not map to exactly one core scope is rejected (fail closed), never widened.

Live: the happy fixture's documents are indexed into a real Elasticsearch 9.6.0 (single node, security off,
loopback); a constant-score search for their IDs returns real hits, which the adapter reads.
"""

from __future__ import annotations

import json
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node

HERE = Path(__file__).parent
RUN = "x-t76"
TENANT = "N"
SCOPES = {"research", "fraud"}  # the core Document.scope values
INDEX = "t76-notes"


def parse(raw: bytes) -> list[dict]:
    """JSON lines of captured responses → normalized records (each keeps the capture time as _at)."""
    out = []
    for line in raw.decode().splitlines():
        if not line.strip():
            continue
        cap = json.loads(line)
        resp = cap["response"]
        if cap["api"] == "_search":
            for h in resp["hits"]["hits"]:
                s = h["_source"]
                out.append({"docId": h["_id"], "version": int(h["_version"]), "op": "index", "result": "hit",
                            "partyId": s.get("partyId"), "offset": s.get("offset"), "acl": sorted(s.get("acl", [])),
                            "_at": cap["at"], "_published": s.get("published"), "_index": h["_index"]})
        elif cap["api"] == "_bulk":
            for item in resp["items"]:
                d = item.get("delete")
                if d is None:
                    continue
                out.append({"docId": d["_id"], "version": int(d.get("_version", 0)), "op": "delete",
                            "result": d["result"], "partyId": None, "offset": None, "acl": [], "_at": cap["at"],
                            "_published": None, "_index": d["_index"]})
        else:
            raise ValueError(f"unsupported api {cap['api']!r}")
    out.sort(key=lambda r: (r["docId"], r["version"], r["op"] == "delete", r["_at"]))
    return out


def exchange(raw: bytes, case: str) -> Exchange:
    recs = parse(raw)
    latest: dict[str, dict] = {}       # last hit per document (state to carry onto a delete)
    acl_seen: dict[str, list] = {}
    revised, rejected, deleted, missing = [], [], [], []
    for r in recs:
        if r["op"] == "index":
            prev = acl_seen.get(r["docId"])
            if prev is not None and prev != r["acl"]:
                revised.append({"docId": r["docId"], "from": prev, "to": r["acl"], "version": r["version"]})
            acl_seen[r["docId"]] = r["acl"]
            latest[r["docId"]] = {**r, "closed": None}
        elif r["result"] == "deleted" and r["docId"] in latest:
            latest[r["docId"]] = {**latest[r["docId"]], "version": r["version"], "_at": r["_at"], "closed": r["_at"]}
            deleted.append(r["docId"])
        else:
            missing.append({"docId": r["docId"], "result": r["result"]})
    eff = Effect()
    for doc_id, r in sorted(latest.items()):
        if len(r["acl"]) != 1 or r["acl"][0] not in SCOPES:
            rejected.append({"docId": doc_id, "reason": f"acl {r['acl']} does not map to exactly one scope"})
            continue
        props = {"source": "elasticsearch", "sourceId": f"{r['_index']}/{doc_id}", "version": r["version"],
                     "observedAt": r["_at"], "effectiveFrom": f"{r['_published']}T00:00:00Z", "run": RUN,
                     "scope": r["acl"][0], "published": r["_published"]}
        if r["closed"]:
            props["effectiveTo"] = r["closed"]
        eff.nodes.append(node("Document", {"tenant": TENANT, "id": doc_id}, **props))
    normalized = [{k: v for k, v in r.items() if not k.startswith("_")} for r in recs]
    outcome = {"records": len(recs), "documents": len(eff.nodes), "aclRevised": revised, "deleted": sorted(deleted),
               "deleteNotApplied": missing, "rejected": rejected,
               "partyIds": sorted({r["partyId"] for r in recs if r["partyId"]})}
    return Exchange(normalized=normalized, effect=eff, outcome=outcome)


def live_check(env) -> LiveResult:
    port = env.port("elasticsearch", 9200)
    base = f"http://127.0.0.1:{port}"
    env.wait_for(lambda: env.http("GET", f"{base}/_cluster/health?wait_for_status=yellow&timeout=5s")[0] == 200, 120)
    _, info = env.http("GET", base + "/")
    version = json.loads(info)["version"]["number"]
    cap = json.loads((HERE / "fixtures/happy.es.jsonl").read_text().splitlines()[0])
    hits = cap["response"]["hits"]["hits"]
    env.http("DELETE", f"{base}/{INDEX}")
    for h in hits:
        st, body = env.http("PUT", f"{base}/{INDEX}/_doc/{h['_id']}?refresh=true", h["_source"])
        if st not in (200, 201):
            raise RuntimeError(f"index {h['_id']}: HTTP {st} {body[:200]!r}")
    st, body = env.http("POST", f"{base}/{INDEX}/_search", {
        "version": True, "size": 100,
        "query": {"constant_score": {"filter": {"ids": {"values": [h["_id"] for h in hits]}}}}})
    if st != 200:
        raise RuntimeError(f"search: HTTP {st} {body[:300]!r}")
    resp = json.loads(body)
    line = json.dumps({"at": cap["at"], "api": "_search", "response": resp}).encode()
    return LiveResult(version=version, exchange=exchange(line, "happy"),
                      detail={"hits": len(resp["hits"]["hits"]), "took": resp["took"], "index": INDEX})


CONTRACT = Contract(
    id="T76",
    source_format="Elasticsearch REST responses (_search hits with _version and _source; _bulk delete items), "
                  "captured as JSON lines with the read time",
    ontology="core",
    cases=[Case("happy", "fixtures/happy.es.jsonl",
                "Three case-note hits become three Documents with their scope from the ACL; the party IDs the hits "
                "name are listed for resolution through the Python driver."),
           Case("edge", "fixtures/edge.es.jsonl",
                "README acceptance: an ACL revision (research → fraud at _version 2) narrows the Document's scope; a "
                "bulk delete closes the Document with effectiveTo; a delete for an unknown ID is reported, not "
                "applied; an ACL naming two scopes is rejected rather than widened.")],
    exchange=exchange,
    live=Live(kind="service", version="9.6.0", check=live_check, compose="live/compose.yml",
              note="elastic/elasticsearch:9.6.0 single node, security off, 512m heap, loopback only"),
    activation="Run the scoped search API's queries with version=true and capture each _search and _bulk response "
               "as one JSON line with its read time; the adapter reads only _id, _version, _index and the partyId, "
               "offset, acl and published fields of _source.",
    upstream="Elasticsearch 9.6.0 REST API",
    license="AGPL-3.0, SSPL-1.0 or Elastic License 2.0 (the project's triple licence; the default distribution is "
            "under the Elastic License 2.0)",
)
