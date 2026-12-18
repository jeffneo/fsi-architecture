"""Architecture F catalog through DataHub (T79): metadata change proposals in, GraphQL out.

DataHub owns the catalog. This adapter:
1. publishes the run's catalog (the f-pricing fixture, standing in for what a customer's DataHub already holds) as
   metadata change proposals: owner groups, datasets with schema and ownership, a data flow with one job per pipeline
   and its inputs and outputs, and a dashboard per report with its upstream datasets and the portfolios and client
   accounts it covers;
2. imports through GraphQL whatever the catalog holds under the run's namespace, as the same table rows and source IDs
   the file loader would write, through the sink statements the ontology generates;
3. retracts (sets effectiveTo, never deletes) datasets, pipelines and reports the catalog no longer returns, telling
   soft-deleted entities (status removed) from ones that are gone, and lineage and ownership edges that disappeared
   between imports; an edge that comes back is reopened;
4. reports coverage gaps instead of assuming completeness: no column-level lineage, no schema, no owner, owners that
   are not teams, dashboards with no upstream or no coverage, lineage to entities outside the catalog, and coverage
   that names records the graph does not hold.

URNs live under a namespace per run and tenant (cf_<run>_<tenant>), so a reset hard-deletes exactly the run's
entities. DataHub skips re-ingesting an unchanged aspect, so a namespace is reused only after reset.

Usage: python -m adapters.T79_datahub.catalog publish --run demo42
       python -m adapters.T79_datahub.catalog import --run demo42
       python -m adapters.T79_datahub.catalog reset --run demo42
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from graph.connection import _env_file, assert_run_id, driver
from graph.load import read_run
from graph.ontology import Ontology
from graph.sink import apply_events, column_types, event_from_row, table_statement
from graph.tools import run_tool

ROOT = Path(__file__).resolve().parents[2]
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "datahub-gms"}
PLATFORM = "urn:li:dataPlatform:postgres"
NODE_TABLES = ("teams", "datasets", "pipelines", "reports")
EDGE_TABLES = ("pipeline_inputs", "pipeline_outputs", "report_feeds", "report_portfolios", "report_clients")
TABLES = NODE_TABLES + EDGE_TABLES
# Datasets whose columns the ontology describes; the published schema comes from there.
DATASET_SCHEMA = {"prices_eod": "prices", "positions_valued": "positions"}
SEARCH_TYPES = ["CORP_GROUP", "DATASET", "DATA_JOB", "DASHBOARD"]
SYSTEM = "urn:li:corpuser:datahub"


class CatalogError(RuntimeError):
    pass


def settings() -> dict[str, str]:
    file = _env_file()
    port = os.environ.get("DATAHUB_GMS_PORT") or file.get("DATAHUB_GMS_PORT") or "8097"
    url = os.environ.get("CF_DATAHUB_URL", f"http://127.0.0.1:{port}")
    host = urlparse(url).hostname or ""
    if host not in LOCAL_HOSTS:
        raise CatalogError(f"refusing non-local DataHub endpoint {host!r}; allowed: {sorted(LOCAL_HOSTS)}")
    return {"url": url.rstrip("/")}


# ---------- URNs ----------
def namespace(run: str, tenant: str) -> str:
    return f"cf_{run}_{tenant}".lower()


def team_urn(ns: str, tid: str) -> str:
    return f"urn:li:corpGroup:{ns}.{tid}"


def dataset_urn(ns: str, did: str) -> str:
    return f"urn:li:dataset:({PLATFORM},{ns}.{did},PROD)"


def flow_urn(ns: str) -> str:
    return f"urn:li:dataFlow:(airflow,{ns},PROD)"


def job_urn(ns: str, pid: str) -> str:
    return f"urn:li:dataJob:({flow_urn(ns)},{pid})"


def dashboard_urn(ns: str, rid: str) -> str:
    return f"urn:li:dashboard:(looker,{ns}.{rid})"


def local_id(ns: str, urn: str) -> str | None:
    """The record ID inside the run's namespace, or None for a URN outside it."""
    pre = ns + "."
    if urn.startswith("urn:li:corpGroup:"):
        name = urn[len("urn:li:corpGroup:"):]
        return name[len(pre):] if name.startswith(pre) else None
    if urn.startswith("urn:li:dataset:("):
        name = urn[len("urn:li:dataset:("):-1].split(",")[1]
        return name[len(pre):] if name.startswith(pre) else None
    if urn.startswith("urn:li:dataJob:("):
        return urn[:-1].rsplit(",", 1)[1] if urn.startswith(f"urn:li:dataJob:({flow_urn(ns)},") else None
    if urn.startswith("urn:li:dashboard:("):
        name = urn[len("urn:li:dashboard:("):-1].split(",", 1)[1]
        return name[len(pre):] if name.startswith(pre) else None
    return None


# ---------- client ----------
class DataHub:
    def __init__(self, url: str | None = None, timeout: float = 30.0):
        self.url, self.timeout = url or settings()["url"], timeout

    def _post(self, path: str, body: dict, restli: bool = False) -> dict:
        headers = {"Content-Type": "application/json"}
        if restli:
            headers["X-RestLi-Protocol-Version"] = "2.0.0"
        req = urllib.request.Request(self.url + path, method="POST", data=json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            raise CatalogError(f"POST {path}: HTTP {e.code} {e.read()[:400].decode(errors='replace')}") from e
        except (OSError, http.client.HTTPException) as e:  # refused, reset, timed out, or not an HTTP server
            raise CatalogError(f"POST {path}: DataHub unreachable at {self.url} ({e}); run make datahub-up") from e
        return json.loads(raw) if raw else {}

    def ingest(self, entity_type: str, urn: str, aspect: str, value: dict) -> None:
        self._post("/aspects?action=ingestProposal", {"proposal": {
            "entityType": entity_type, "entityUrn": urn, "changeType": "UPSERT", "aspectName": aspect,
            "aspect": {"value": json.dumps(value, sort_keys=True), "contentType": "application/json"}}}, restli=True)

    def hard_delete(self, urn: str) -> None:
        self._post("/entities?action=delete", {"urn": urn}, restli=True)

    def graphql(self, query: str, variables: dict | None = None) -> dict:
        out = self._post("/api/graphql", {"query": query, "variables": variables or {}})
        if out.get("errors"):
            raise CatalogError(f"GraphQL: {json.dumps(out['errors'])[:400]}")
        return out["data"]

    def search(self, ns: str) -> list[str]:
        """URNs in the namespace that search returns (soft-deleted entities are left out by DataHub)."""
        q = ("query($scroll: String) { scrollAcrossEntities(input: {types: [" + ", ".join(SEARCH_TYPES) + "], "
             'query: "*", count: 500, scrollId: $scroll}) { nextScrollId searchResults { entity { urn } } } }')
        urns, scroll = [], None
        while True:
            page = self.graphql(q, {"scroll": scroll})["scrollAcrossEntities"]
            urns += [r["entity"]["urn"] for r in page["searchResults"]]
            scroll = page.get("nextScrollId")
            if not scroll:
                break
        return sorted(u for u in set(urns) if local_id(ns, u) is not None)


# ---------- publish ----------
def _props(row: dict) -> dict[str, str]:
    """Record metadata kept with the entity so an import reproduces the source's own times and version."""
    return {"cf.version": str(row["version"]), "cf.observedAt": row["observedAt"],
            "cf.effectiveFrom": row["effectiveFrom"]}


def _schema(onto: Ontology, did: str) -> dict | None:
    table = DATASET_SCHEMA.get(did)
    if table is None:
        return None
    ctypes = column_types(onto, table)
    kinds = {"INTEGER": "NumberType", "BOOLEAN": "BooleanType", "ZONED DATETIME": "TimeType"}
    fields = [{"fieldPath": c["name"], "nativeDataType": ctypes.get(c["name"], ("STRING",))[0].lower(),
               "type": {"type": {f"com.linkedin.schema.{kinds.get(ctypes.get(c['name'], ('STRING',))[0], 'StringType')}": {}}}}
              for c in onto.tables[table]["columns"] if c["name"] not in ("tenant", "run")]
    return {"schemaName": did, "platform": PLATFORM, "version": 0, "hash": "",
            "platformSchema": {"com.linkedin.schema.OtherSchema": {"rawSchema": ""}}, "fields": fields}


def _owners(ns: str, team: str | None) -> dict:
    stamp = {"time": 0, "actor": SYSTEM}
    return {"owners": [{"owner": team_urn(ns, team), "type": "TECHNICAL_OWNER"}] if team else [],
            "lastModified": stamp}


def proposals(onto: Ontology, ns: str, rows: dict[str, list[dict]]) -> list[tuple[str, str, str, dict]]:
    """(entityType, urn, aspect, value) for one tenant's catalog rows, owners before what they own."""
    stamp = {"time": 0, "actor": SYSTEM}
    out = []
    for r in rows.get("teams", []):
        out.append(("corpGroup", team_urn(ns, r["id"]), "corpGroupInfo",
                    {"displayName": r["name"], "admins": [], "members": [], "groups": []}))
    for r in rows.get("datasets", []):
        u = dataset_urn(ns, r["id"])
        out.append(("dataset", u, "datasetProperties", {"name": r["name"], "customProperties": _props(r)}))
        if (sch := _schema(onto, r["id"])) is not None:
            out.append(("dataset", u, "schemaMetadata", sch))
        out.append(("dataset", u, "ownership", _owners(ns, r.get("ownerTeamId") or None)))
        out.append(("dataset", u, "status", {"removed": False}))
    pipes = rows.get("pipelines", [])
    if pipes:
        out.append(("dataFlow", flow_urn(ns), "dataFlowInfo", {"name": ns, "customProperties": {}}))
    ins: dict[str, list[str]] = {}
    outs: dict[str, list[str]] = {}
    for r in rows.get("pipeline_inputs", []):
        ins.setdefault(r["pipelineId"], []).append(dataset_urn(ns, r["datasetId"]))
    for r in rows.get("pipeline_outputs", []):
        outs.setdefault(r["pipelineId"], []).append(dataset_urn(ns, r["datasetId"]))
    for r in pipes:
        u = job_urn(ns, r["id"])
        out.append(("dataJob", u, "dataJobInfo",
                    {"name": r["name"], "type": {"string": "BATCH"}, "customProperties": _props(r)}))
        out.append(("dataJob", u, "dataJobInputOutput",
                    {"inputDatasets": sorted(ins.get(r["id"], [])), "outputDatasets": sorted(outs.get(r["id"], []))}))
        out.append(("dataJob", u, "status", {"removed": False}))
    feeds: dict[str, list[str]] = {}
    ports: dict[str, list[str]] = {}
    clients: dict[str, list[str]] = {}
    for r in rows.get("report_feeds", []):
        feeds.setdefault(r["reportId"], []).append(r["datasetId"])
    for r in rows.get("report_portfolios", []):
        ports.setdefault(r["reportId"], []).append(r["portfolioId"])
    for r in rows.get("report_clients", []):
        clients.setdefault(r["reportId"], []).append(r["clientAccountId"])
    for r in rows.get("reports", []):
        u = dashboard_urn(ns, r["id"])
        props = {**_props(r), "coversPortfolios": ",".join(sorted(ports.get(r["id"], []))),
                 "coversClientAccounts": ",".join(sorted(clients.get(r["id"], [])))}
        out.append(("dashboard", u, "dashboardInfo", {
            "title": r["name"], "description": "", "charts": [], "customProperties": props,
            "datasetEdges": [{"destinationUrn": dataset_urn(ns, d)} for d in sorted(feeds.get(r["id"], []))],
            "lastModified": {"created": stamp, "lastModified": stamp}}))
        out.append(("dashboard", u, "ownership", _owners(ns, r.get("ownerTeamId") or None)))
        out.append(("dashboard", u, "status", {"removed": False}))
    return out


def _run_rows(run: str) -> dict[str, dict[str, list[dict]]]:
    """The run's catalog rows by tenant and table."""
    _, rows = read_run(run)
    out: dict[str, dict[str, list[dict]]] = {}
    for t in TABLES:
        for r in sorted(rows.get(t, []), key=lambda r: r["sourceId"]):
            out.setdefault(r["tenant"], {}).setdefault(t, []).append(r)
    return out


def publish(run: str, dh: DataHub | None = None, wait_s: float = 120.0) -> dict:
    """Write the run's catalog to DataHub, then wait until search returns every published entity."""
    assert_run_id(run)
    dh = dh or DataHub()
    onto = Ontology.load().validate()
    out = {}
    for tenant, rows in sorted(_run_rows(run).items()):
        ns = namespace(run, tenant)
        props = proposals(onto, ns, rows)
        t0 = time.perf_counter()
        for etype, urn, aspect, value in props:
            dh.ingest(etype, urn, aspect, value)
        want = {u for e, u, _, _ in props if e != "dataFlow"}
        seen = wait_indexed(dh, ns, want, wait_s)
        out[tenant] = {"namespace": ns, "proposals": len(props), "entities": len(want), "indexed": len(seen),
                       "ms": round((time.perf_counter() - t0) * 1000, 1)}
    return out


def wait_indexed(dh: DataHub, ns: str, want: set[str], wait_s: float, gone: set[str] = frozenset()) -> set[str]:
    """Poll search until it returns every URN in `want` and none in `gone` (the index trails the write)."""
    deadline = time.monotonic() + wait_s
    while True:
        seen = set(dh.search(ns))
        if want <= seen and not (gone & seen):
            return seen
        if time.monotonic() > deadline:
            raise CatalogError(f"DataHub search did not catch up in {wait_s}s: missing {sorted(want - seen)}, "
                               f"still listed {sorted(gone & seen)}")
        time.sleep(1.0)


def soft_delete(dh: DataHub, etype: str, urn: str, removed: bool = True) -> None:
    dh.ingest(etype, urn, "status", {"removed": removed})


# ---------- import ----------
_ENTITY_Q = {
    "CORP_GROUP": "corpGroup(urn: $urn) { urn properties { displayName } }",
    "DATASET": """dataset(urn: $urn) { urn status { removed } properties { name customProperties { key value } }
        ownership { owners { owner { __typename ... on CorpGroup { urn } ... on CorpUser { urn } } } }
        schemaMetadata { fields { fieldPath } } }""",
    "DATA_JOB": """dataJob(urn: $urn) { urn status { removed } properties { name customProperties { key value } }
        inputOutput { inputDatasets { urn } outputDatasets { urn }
                      fineGrainedLineages { upstreams { urn path } downstreams { urn path } } } }""",
    "DASHBOARD": """dashboard(urn: $urn) { urn status { removed } properties { name customProperties { key value } }
        ownership { owners { owner { __typename ... on CorpGroup { urn } ... on CorpUser { urn } } } }
        relationships(input: {types: ["Consumes"], direction: OUTGOING, start: 0, count: 500}) {
          relationships { entity { urn } } } }""",
}
_KIND = {"urn:li:corpGroup:": "CORP_GROUP", "urn:li:dataset:": "DATASET", "urn:li:dataJob:": "DATA_JOB",
         "urn:li:dashboard:": "DASHBOARD"}


def kind(urn: str) -> str:
    return next(k for p, k in _KIND.items() if urn.startswith(p))


def fetch(dh: DataHub, urn: str) -> dict | None:
    k = kind(urn)
    field = _ENTITY_Q[k].split("(", 1)[0]
    return dh.graphql(f"query($urn: String!) {{ {_ENTITY_Q[k]} }}", {"urn": urn}).get(field)


def _cp(ent: dict) -> dict[str, str]:
    return {p["key"]: p["value"] for p in ((ent.get("properties") or {}).get("customProperties") or [])}


def _owner_teams(ns: str, ent: dict) -> tuple[list[str], list[str]]:
    """(team IDs in the namespace, other owner URNs)."""
    teams, other = [], []
    for o in ((ent.get("ownership") or {}).get("owners") or []):
        u = o["owner"]["urn"]
        tid = local_id(ns, u) if u.startswith("urn:li:corpGroup:") else None
        (teams if tid else other).append(tid or u)
    return sorted(teams), sorted(other)


def rows_from_catalog(ns: str, tenant: str, run: str, entities: dict[str, dict], at: str) -> tuple[dict, dict]:
    """Table rows (strings, the CSV's columns) from fetched entities, and the coverage gaps found on the way."""
    gaps: dict[str, list] = {k: [] for k in (
        "columnLevelLineage", "datasetsWithoutSchema", "datasetsWithoutOwner", "reportsWithoutOwner",
        "ownersNotTeams", "multipleOwners", "reportsWithoutUpstream", "reportsWithoutCoverage", "lineageOutsideCatalog")}
    rows: dict[str, list[dict]] = {t: [] for t in TABLES}

    def base(ent: dict, sid: str, props: dict | None = None) -> dict:
        p = props if props is not None else _cp(ent)
        return {"tenant": tenant, "source": "catalog", "sourceId": sid, "version": p.get("cf.version", "1"),
                "observedAt": p.get("cf.observedAt", at), "effectiveFrom": p.get("cf.effectiveFrom", at),
                "effectiveTo": "", "run": run}

    by_kind: dict[str, list[tuple[str, dict]]] = {}
    for urn, ent in sorted(entities.items()):
        by_kind.setdefault(kind(urn), []).append((local_id(ns, urn), ent))
    in_catalog = {k: {i for i, _ in v} for k, v in by_kind.items()}

    def owner(what: str, rid: str, ent: dict) -> str:
        teams, other = _owner_teams(ns, ent)
        if other:
            gaps["ownersNotTeams"].append({"entity": rid, "owners": other})
        if not teams:
            gaps[f"{what}WithoutOwner"].append(rid)
            return ""
        if len(teams) > 1:
            gaps["multipleOwners"].append({"entity": rid, "teams": teams, "kept": teams[0]})
        return teams[0]

    for tid, ent in by_kind.get("CORP_GROUP", []):
        rows["teams"].append({**base(ent, tid, {}), "id": tid,
                              "name": (ent.get("properties") or {}).get("displayName") or tid})
    for did, ent in by_kind.get("DATASET", []):
        if not ((ent.get("schemaMetadata") or {}).get("fields")):
            gaps["datasetsWithoutSchema"].append(did)
        rows["datasets"].append({**base(ent, did), "id": did, "name": (ent.get("properties") or {}).get("name") or did,
                                 "ownerTeamId": owner("datasets", did, ent)})
    for pid, ent in by_kind.get("DATA_JOB", []):
        io = ent.get("inputOutput") or {}
        if not io.get("fineGrainedLineages"):
            gaps["columnLevelLineage"].append(pid)
        rows["pipelines"].append({**base(ent, pid), "id": pid, "name": (ent.get("properties") or {}).get("name") or pid})
        for side, table, sid in (("inputDatasets", "pipeline_inputs", "{d}>{p}"),
                                 ("outputDatasets", "pipeline_outputs", "{p}>{d}")):
            for d in io.get(side) or []:
                did = local_id(ns, d["urn"])
                if did is None or did not in in_catalog.get("DATASET", set()):
                    gaps["lineageOutsideCatalog"].append({"pipeline": pid, "dataset": d["urn"]})
                    continue
                rows[table].append({**base(ent, sid.format(d=did, p=pid)), "datasetId": did, "pipelineId": pid})
    for rid, ent in by_kind.get("DASHBOARD", []):
        p = _cp(ent)
        rows["reports"].append({**base(ent, rid), "id": rid, "name": (ent.get("properties") or {}).get("name") or rid,
                                "ownerTeamId": owner("reports", rid, ent)})
        ups = [r["entity"]["urn"] for r in ((ent.get("relationships") or {}).get("relationships") or [])]
        if not ups:
            gaps["reportsWithoutUpstream"].append(rid)
        for u in sorted(ups):
            did = local_id(ns, u)
            if did is None or did not in in_catalog.get("DATASET", set()):
                gaps["lineageOutsideCatalog"].append({"report": rid, "dataset": u})
                continue
            rows["report_feeds"].append({**base(ent, f"{did}>{rid}"), "datasetId": did, "reportId": rid})
        ports = [x for x in p.get("coversPortfolios", "").split(",") if x]
        clients = [x for x in p.get("coversClientAccounts", "").split(",") if x]
        if not ports and not clients:
            gaps["reportsWithoutCoverage"].append(rid)
        for x in ports:
            rows["report_portfolios"].append({**base(ent, f"{rid}>{x}"), "reportId": rid, "portfolioId": x})
        for x in clients:
            rows["report_clients"].append({**base(ent, f"{rid}>{x}"), "reportId": rid, "clientAccountId": x})
    for v in rows.values():
        v.sort(key=lambda r: r["sourceId"])
    return rows, gaps


def import_catalog(run: str, dh: DataHub | None = None, at: str | None = None, write_evidence: bool = True) -> dict:
    """Read the run's namespaces back through GraphQL into Neo4j; retract what the catalog no longer holds."""
    assert_run_id(run)
    dh = dh or DataHub()
    at = at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    onto = Ontology.load().validate()
    stmts = {t: table_statement(onto, t) for t in TABLES}
    tenants = sorted(_run_rows(run))
    report: dict = {"run": run, "at": at, "tenants": {}}
    drv, db = driver(write=True)
    with drv, drv.session(database=db) as s:
        for tenant in tenants:
            ns = namespace(run, tenant)
            t0 = time.perf_counter()
            urns = dh.search(ns)
            entities = {u: e for u in urns if (e := fetch(dh, u)) is not None and not (e.get("status") or {}).get("removed")}
            t1 = time.perf_counter()
            rows, gaps = rows_from_catalog(ns, tenant, run, entities, at)
            state = run_tool(s, "catalog_state", tenant=tenant)[0]
            # owner changes: the old OWNED_BY edge is retracted and the entity's next version carries the new owner
            current = {o["id"]: o for o in state["owners"] if o.get("id")}
            changed = []
            for t in ("datasets", "reports"):
                for r in rows[t]:
                    cur = current.get(r["id"])
                    if cur and cur["ownerTeamId"] != (r["ownerTeamId"] or None):
                        r["version"] = str(max(int(r["version"]), int(cur["version"]) + 1))
                        r["observedAt"] = r["effectiveFrom"] = at
                        changed.append(r["id"])
                    elif cur and int(cur["version"]) > int(r["version"]):
                        # an earlier import recorded a later version (an owner change); the catalog's stamp is older
                        r |= {"version": str(cur["version"]), "observedAt": _iso(cur["observedAt"]),
                              "effectiveFrom": _iso(cur["effectiveFrom"])}
            # the catalog does not date lineage: an edge the graph already holds keeps its recorded start, and one
            # the graph has not seen open starts at this import
            starts = {e["sourceId"]: _iso(e["effectiveFrom"]) for e in state["edgeStarts"] if e.get("sourceId")}
            # nor teams (corpGroupInfo has no custom properties): a known team keeps its recorded version and times
            known = {t["id"]: t for t in state["teams"] if t.get("id")}
            for r in rows["teams"]:
                if (k := known.get(r["id"])) is not None:
                    r |= {"version": str(k["version"]), "observedAt": _iso(k["observedAt"]),
                          "effectiveFrom": _iso(k["effectiveFrom"])}
            for t in EDGE_TABLES:
                for r in rows[t]:
                    r["effectiveFrom"] = starts.get(r["sourceId"], at)
            present_entities = {r["id"] for t in ("datasets", "pipelines", "reports") for r in rows[t]}
            present_edges = {r["sourceId"] for t in EDGE_TABLES for r in rows[t]}
            present_edges |= {r["sourceId"] for t in ("datasets", "reports") for r in rows[t]
                              if r["ownerTeamId"] and r["id"] not in changed}
            graph_entities = set(state["datasets"]) | set(state["pipelines"]) | set(state["reports"])
            gone_entities = sorted(graph_entities - present_entities)
            gone_edges = sorted(set(state["edges"]) - present_edges)
            removed = classify_gone(dh, ns, gone_entities, state)
            ret = {"entities": 0, "edges": 0}
            if gone_entities or gone_edges:
                ret = run_tool(s, "catalog_retract", tenant=tenant, entityIds=gone_entities,
                               edgeSourceIds=gone_edges, retractedAt=at)[0]
            events = [event_from_row(onto, t, r) for t in TABLES for r in rows[t]]
            res = apply_events(s, events, stmts)
            if res.rejected:
                raise CatalogError(f"catalog import rejected rows: {res.rejected[:3]}")
            gaps["coverageNotInGraph"] = [{"table": p["event"]["table"], "sourceId": p["event"]["sourceId"]}
                                          for p in res.pending]
            t2 = time.perf_counter()
            report["tenants"][tenant] = {
                "namespace": ns, "entities": {k: sum(1 for u in entities if kind(u) == k) for k in SEARCH_TYPES},
                "fields": sum(len((e.get("schemaMetadata") or {}).get("fields") or []) for e in entities.values()),
                "rows": {t: len(v) for t, v in rows.items()}, "accepted": res.accepted, "duplicate": res.duplicate,
                "ownerChanges": sorted(changed), "retracted": {"entities": gone_entities, "edges": gone_edges,
                                                                "written": ret, "why": removed},
                "gaps": gaps, "coverage": coverage(rows, gaps),
                "timingsMs": {"read": round((t1 - t0) * 1000, 1), "apply": round((t2 - t1) * 1000, 1)}}
    if write_evidence:
        p = ROOT / "evidence/runs" / run / "f-catalog.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(report, indent=2, default=str) + "\n")
    return report


def _iso(v) -> str:
    """Neo4j datetime (or ISO string) -> second-precision UTC ISO 8601, as the sink expects."""
    if hasattr(v, "to_native"):
        v = v.to_native()
    if isinstance(v, datetime):
        return v.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return str(v)


def classify_gone(dh: DataHub, ns: str, ids: list[str], state: dict) -> dict[str, str]:
    """softDeleted (status removed) or absent, for each graph entity the catalog search no longer returns."""
    out = {}
    for i in ids:
        urn = (dataset_urn(ns, i) if i in state["datasets"] else job_urn(ns, i) if i in state["pipelines"]
               else dashboard_urn(ns, i))
        ent = fetch(dh, urn)
        removed = ent is not None and (ent.get("status") or {}).get("removed")
        exists = ent is not None and ent.get("properties") is not None
        out[i] = "softDeleted" if removed else ("notInSearch" if exists else "absent")
    return out


def coverage(rows: dict, gaps: dict) -> dict:
    """Share of catalog entities with each kind of metadata the impact answer relies on."""
    def share(have: int, total: int) -> dict:
        return {"have": have, "total": total, "ratio": round(have / total, 3) if total else None}
    ds, pl, rp = len(rows["datasets"]), len(rows["pipelines"]), len(rows["reports"])
    return {"datasetOwners": share(ds - len(gaps["datasetsWithoutOwner"]), ds),
            "datasetSchemas": share(ds - len(gaps["datasetsWithoutSchema"]), ds),
            "tableLevelLineage": share(sum(1 for p in rows["pipelines"]
                                           if any(r["pipelineId"] == p["id"] for r in rows["pipeline_inputs"])), pl),
            "columnLevelLineage": share(pl - len(gaps["columnLevelLineage"]), pl),
            "reportOwners": share(rp - len(gaps["reportsWithoutOwner"]), rp),
            "reportUpstreams": share(rp - len(gaps["reportsWithoutUpstream"]), rp),
            "reportCoverage": share(rp - len(gaps["reportsWithoutCoverage"]), rp)}


# ---------- reset ----------
def reset(run: str, dh: DataHub | None = None) -> dict:
    """Hard-delete the run's entities (searched, plus every URN the run's rows name, which covers soft-deleted ones)."""
    assert_run_id(run)
    dh = dh or DataHub()
    onto = Ontology.load().validate()
    gone = []
    for tenant, rows in sorted(_run_rows(run).items()):
        ns = namespace(run, tenant)
        urns = set(dh.search(ns)) | {u for _, u, _, _ in proposals(onto, ns, rows)}
        for u in sorted(urns):
            dh.hard_delete(u)
            gone.append(u)
    return {"deleted": len(gone)}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["publish", "import", "sync", "reset"])
    ap.add_argument("--run", default="demo42")
    a = ap.parse_args(argv)
    try:
        if a.command == "publish":
            out = publish(a.run)
        elif a.command == "import":
            out = import_catalog(a.run)
        elif a.command == "sync":
            out = {"published": publish(a.run), "imported": import_catalog(a.run)}
        else:
            out = reset(a.run)
    except CatalogError as e:
        print(f"catalog: {e}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
