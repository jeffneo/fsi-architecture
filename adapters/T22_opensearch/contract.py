"""T22 OpenSearch: claim-note search hits → permitted document IDs and the entity IDs to traverse from (README T22).

Source: OpenSearch REST responses, captured one per line (JSON lines) with the read time and, for a search, the
caller's scopes as the gateway resolved them:
  {"at": "<RFC 3339>", "api": "_search", "caller": {"scopes": [...]}, "response": <_search body>}
  {"at": "<RFC 3339>", "api": "_bulk", "response": <_bulk body>}
Normalized: one record per hit: docId, score, entityIds, acl (README "Search JSON docId,score,entityIds,acl").
Effect: none (operational). The adapter decides which hits may seed a graph traversal; the traversal itself runs
through the core's canonical tools with the same scopes.
README acceptance ("Apply document permissions again on traversal and synchronize deletions"): the search's own
filter is not trusted. Every hit's ACL is checked again against the caller's scopes (a hit is permitted when its ACL
names one of them); a document deleted by an earlier _bulk is dropped even when a lagging replica still returns it.

Live: the happy fixture's documents are indexed into a real OpenSearch 3.10.1 (single node, security plugin
disabled, loopback); a constant-score search filtered by the caller's scopes returns real hits, which the adapter
reads. Constant score keeps _score comparable (1.0); BM25 ranking itself is not part of the check.
"""

from __future__ import annotations

import json
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
INDEX = "t22-claim-notes"


def _lines(raw: bytes) -> list[dict]:
    return [json.loads(x) for x in raw.decode().splitlines() if x.strip()]


def exchange(raw: bytes, case: str) -> Exchange:
    deleted: dict[str, str] = {}
    normalized, searches = [], []
    for cap in _lines(raw):
        if cap["api"] == "_bulk":
            for item in cap["response"]["items"]:
                d = item.get("delete")
                if d and d["result"] == "deleted":
                    deleted[d["_id"]] = cap["at"]
            continue
        if cap["api"] != "_search":
            raise ValueError(f"unsupported api {cap['api']!r}")
        scopes = set(cap["caller"]["scopes"])
        permitted, withheld, dropped = [], 0, []
        for h in cap["response"]["hits"]["hits"]:
            s = h["_source"]
            rec = {"docId": h["_id"], "score": round(float(h["_score"]), 4),
                   "entityIds": sorted(s.get("entityIds", [])), "acl": sorted(s.get("acl", []))}
            normalized.append(rec)
            if h["_id"] in deleted:
                dropped.append(h["_id"])
            elif not scopes & set(rec["acl"]):
                withheld += 1
            else:
                permitted.append({"docId": rec["docId"], "score": rec["score"], "entityIds": rec["entityIds"]})
        permitted.sort(key=lambda p: (-p["score"], p["docId"]))
        searches.append({"at": cap["at"], "scopes": sorted(scopes), "hits": len(cap["response"]["hits"]["hits"]),
                         "permitted": permitted, "withheld": withheld, "droppedDeleted": sorted(dropped),
                         "traverseFrom": sorted({e for p in permitted for e in p["entityIds"]})})
    normalized.sort(key=lambda r: (r["docId"], -r["score"], r["acl"]))
    return Exchange(normalized=normalized, effect=None,
                    outcome={"searches": searches, "deletionsKnown": sorted(deleted)})


def live_check(env) -> LiveResult:
    port = env.port("opensearch", 9200)
    base = f"http://127.0.0.1:{port}"
    env.wait_for(lambda: env.http("GET", f"{base}/_cluster/health?wait_for_status=yellow&timeout=5s")[0] == 200, 180)
    _, info = env.http("GET", base + "/")
    version = json.loads(info)["version"]["number"]
    cap = _lines((HERE / "fixtures/happy.os.jsonl").read_bytes())[0]
    hits = cap["response"]["hits"]["hits"]
    env.http("DELETE", f"{base}/{INDEX}")
    st, body = env.http("PUT", f"{base}/{INDEX}", {"mappings": {"properties": {
        "acl": {"type": "keyword"}, "entityIds": {"type": "keyword"}, "text": {"type": "text"}}}})
    if st != 200:
        raise RuntimeError(f"create index: HTTP {st} {body[:200]!r}")
    for h in hits:
        st, body = env.http("PUT", f"{base}/{INDEX}/_doc/{h['_id']}?refresh=true", h["_source"])
        if st not in (200, 201):
            raise RuntimeError(f"index {h['_id']}: HTTP {st} {body[:200]!r}")
    st, body = env.http("POST", f"{base}/{INDEX}/_search", {"size": 100, "query": {"constant_score": {"filter": {
        "bool": {"filter": [{"ids": {"values": [h["_id"] for h in hits]}},
                            {"terms": {"acl": cap["caller"]["scopes"]}}]}}}}})
    if st != 200:
        raise RuntimeError(f"search: HTTP {st} {body[:300]!r}")
    resp = json.loads(body)
    line = json.dumps({"at": cap["at"], "api": "_search", "caller": cap["caller"], "response": resp}).encode()
    return LiveResult(version=version, exchange=exchange(line, "happy"),
                      detail={"hits": len(resp["hits"]["hits"]), "took": resp["took"], "index": INDEX})


CONTRACT = Contract(
    id="T22",
    source_format="OpenSearch REST responses (_search hits; _bulk delete items), captured as JSON lines with the "
                  "read time and the caller's scopes",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.os.jsonl",
                "A research reviewer's search returns two claim notes; both are permitted and their entity IDs "
                "become the starting points of the cited graph traversal."),
           Case("edge", "fixtures/edge.os.jsonl",
                "README acceptance: a fraud-only note returned by a search whose filter missed it is withheld when "
                "permissions are applied again; a note deleted by _bulk is dropped from a later search that a lagging "
                "replica still answers with it.")],
    exchange=exchange,
    live=Live(kind="service", version="3.10.1", check=live_check, compose="live/compose.yml",
              note="opensearchproject/opensearch:3.10.1 single node, security plugin disabled, 512m heap"),
    activation="Capture each _search response with the caller's resolved scopes, and each _bulk response, as one "
               "JSON line; the adapter reads only _id, _score and the entityIds and acl fields of _source and never "
               "relies on the query's own permission filter.",
    upstream="OpenSearch 3.10.1 REST API",
    license="Apache-2.0",
)
