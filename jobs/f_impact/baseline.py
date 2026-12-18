"""Architecture F baseline: answering "what did the bad PX7 price touch?" the way a team can today, without the graph.

Three separate lookups, each timed, whose outputs someone then has to put side by side:
1. federated query: positions in the priced security joined with the price versions and the client accounts the
   portfolios back. Through Trino (lake + PostgreSQL catalogs) when it is reachable, otherwise from the run's files
   with the same logic. The arithmetic is the valuation job's, so differences are coverage, not rounding.
2. catalog search: find the price dataset in DataHub, follow its downstream lineage, then look up each result's owner.
   DataHub when reachable, otherwise the run's catalog rows one hop at a time.
3. entitlement checks: OpenFGA ListUsers (viewer) on each affected portfolio at the asOf time.

The graph answer (GET /incidents/{priceId}/impact through the gateway) is fetched and timed the same way, and every
dependency in it is marked found or missed by the baseline: money by portfolio and client account, the lineage path,
reports, owners, which affected records each report covers, and who could see them (now, or only while the bad
price was live).

Usage: python -m jobs.f_impact.baseline --run demo42 [--price PX7] [--as-of 2026-06-02T12:00:00Z]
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
from pathlib import Path

from adapters.T77_trino import federation
from adapters.T79_datahub import catalog
from adapters.T80_openfga import fga
from graph.connection import assert_run_id
from graph.load import read_run
from jobs.f_impact import valuation

ROOT = Path(__file__).resolve().parents[2]
AS_OF = "2026-06-02T12:00:00Z"


class BaselineError(RuntimeError):
    pass


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 1)


# ---------- 1. federated query ----------
def _money_rows(versions: list[dict], positions: list[dict], backs: list[dict]) -> dict:
    sec = versions[0]["securityId"]
    held = [p for p in positions if p["securityId"] == sec and p.get("units") not in (None, "")]
    if not held:
        return {"overstatementMinor": 0, "portfolios": [], "clientAccounts": []}
    newest = max(p["snapshotId"] for p in held)
    pos = [{"positionId": p["id"], "portfolioId": p["portfolioId"], "units": int(p["units"]),
            "currency": p["currency"], "snapshotId": p["snapshotId"],
            "clients": [{"clientAccountId": b["clientAccountId"], "shareBps": int(b["shareBps"])}
                        for b in backs if b["portfolioId"] == p["portfolioId"]]}
           for p in held if p["snapshotId"] == newest]
    vs = [{**v, "version": int(v["version"]), "priceMinor": int(v["priceMinor"]), "priceScale": int(v["priceScale"]),
           "priceId": v["id"], "supersedesVersion": int(v["prevVersion"]) if v.get("prevVersion") else None}
          for v in sorted(versions, key=lambda v: int(v["version"]))]
    return valuation.compute(vs, sorted(pos, key=lambda p: p["portfolioId"]))


def federated_query(run: str, tenant: str, price: str) -> dict:
    t0 = time.perf_counter()
    r, tn, px = federation.lit(run), federation.lit(tenant), federation.lit(price)
    try:
        versions = federation.records(
            f"SELECT id, version, priceminor, pricescale, currency, observedat, securityid, datasetid, prevversion "
            f"FROM pg.f_sources.prices WHERE run = {r} AND tenant = {tn} AND id = {px} ORDER BY version")
        if not versions:
            raise federation.FederationError("no prices in pg.f_sources: run make federate first")
        sec = federation.lit(versions[0]["securityid"])
        positions = federation.records(
            f"SELECT id, portfolioid, securityid, snapshotid, units, currency FROM {federation.LAKE} "
            f"WHERE run = {r} AND tenant = {tn} AND securityid = {sec}")
        backs = federation.records(
            f"SELECT portfolioid, clientaccountid, sharebps FROM pg.f_sources.backs WHERE run = {r} AND tenant = {tn}")
        via, queries = "trino", 3
    except federation.FederationError as e:
        _, rows = read_run(run)
        versions = [v for v in rows["prices"] if v["tenant"] == tenant and v["id"] == price]
        positions = [p for p in rows["positions"] if p["tenant"] == tenant]
        backs = [b for b in rows["backs"] if b["tenant"] == tenant]
        via, queries, why = "files", 3, str(e)
    else:
        why = None
    names = {"priceminor": "priceMinor", "pricescale": "priceScale", "observedat": "observedAt",
             "securityid": "securityId", "datasetid": "datasetId", "portfolioid": "portfolioId",
             "snapshotid": "snapshotId", "prevversion": "prevVersion", "clientaccountid": "clientAccountId", "sharebps": "shareBps"}

    def norm(rs):
        return [{names.get(k, k): ("" if v is None else str(v)) for k, v in x.items()} for x in rs]
    money = _money_rows(norm(versions), norm(positions), norm(backs))
    return {"via": via, "fallbackReason": why, "queries": queries, "ms": _ms(t0),
            "currency": money.get("currency"), "overstatementMinor": money["overstatementMinor"],
            "byPortfolioMinor": {p["portfolioId"]: p["deltaMinor"] for p in money["portfolios"]},
            "byClientAccountMinor": {c["clientAccountId"]: c["deltaMinor"] for c in money["clientAccounts"]},
            "datasetId": money.get("datasetId"), "window": money.get("window")}


# ---------- 2. catalog search ----------
def catalog_search(run: str, tenant: str, dataset: str) -> dict:
    t0 = time.perf_counter()
    ns = catalog.namespace(run, tenant)
    calls = 0
    try:
        dh = catalog.DataHub(timeout=10)
        hits = dh.graphql('query($q: String!) { searchAcrossEntities(input: {types: [DATASET], query: $q, start: 0, '
                          'count: 20}) { searchResults { entity { urn } } } }', {"q": dataset})
        calls += 1
        urn = next((h["entity"]["urn"] for h in hits["searchAcrossEntities"]["searchResults"]
                    if catalog.local_id(ns, h["entity"]["urn"]) == dataset), None)
        if urn is None:
            raise catalog.CatalogError(f"{dataset} not found in DataHub under {ns}: run make catalog-sync")
        down = dh.graphql('query($u: String!) { searchAcrossLineage(input: {urn: $u, direction: DOWNSTREAM, '
                          'query: "*", start: 0, count: 500}) { searchResults { degree entity { urn type } } } }',
                          {"u": urn})["searchAcrossLineage"]["searchResults"]
        calls += 1
        found = {"DATASET": [dataset], "DATA_JOB": [], "DASHBOARD": []}
        degree = {dataset: 0}
        for d in down:
            i = catalog.local_id(ns, d["entity"]["urn"])
            if i is not None and d["entity"]["type"] in found:
                found[d["entity"]["type"]].append(i)
                degree[i] = d["degree"]
        owners = {}
        for kind, ids in (("DATASET", found["DATASET"]), ("DASHBOARD", found["DASHBOARD"])):
            for i in ids:
                u = catalog.dataset_urn(ns, i) if kind == "DATASET" else catalog.dashboard_urn(ns, i)
                ent = catalog.fetch(dh, u)
                calls += 1
                teams, _ = catalog._owner_teams(ns, ent or {})
                if teams:
                    owners[i] = teams[0]
        via, why = "datahub", None
    except catalog.CatalogError as e:
        _, rows = read_run(run)
        rs = {t: [r for r in rows.get(t, []) if r["tenant"] == tenant] for t in catalog.TABLES}
        jobs = sorted(r["pipelineId"] for r in rs["pipeline_inputs"] if r["datasetId"] == dataset)
        reports = sorted(r["reportId"] for r in rs["report_feeds"] if r["datasetId"] == dataset)
        found = {"DATASET": [dataset], "DATA_JOB": jobs, "DASHBOARD": reports}
        degree = {dataset: 0, **{j: 1 for j in jobs}, **{r: 1 for r in reports}}
        owners = {r["id"]: r["ownerTeamId"] for t in ("datasets", "reports") for r in rs[t]
                  if r["id"] in found["DATASET"] + reports and r["ownerTeamId"]}
        via, why, calls = "files (one hop)", str(e), 3
    return {"via": via, "fallbackReason": why, "calls": calls, "ms": _ms(t0),
            "datasets": sorted(found["DATASET"]), "pipelines": sorted(found["DATA_JOB"]),
            "reports": sorted(found["DASHBOARD"]), "owners": dict(sorted(owners.items())), "degree": degree}


# ---------- 3. entitlement checks ----------
def entitlement_checks(run: str, tenant: str, portfolios: list[str], as_of: str) -> dict:
    t0 = time.perf_counter()
    client = fga.Fga()
    store = next((s["id"] for s in client.stores() if s["name"] == fga.store_name(run, tenant)), None)
    if store is None:
        raise BaselineError(f"no OpenFGA store {fga.store_name(run, tenant)}: run make seed")
    model = client.latest_model(store)["id"]
    viewers = {p: client.list_users(store, model, f"portfolio:{p}", "viewer", as_of) for p in portfolios}
    return {"via": "openfga list-users", "calls": len(portfolios) + 2, "ms": _ms(t0), "asOf": as_of,
            "viewers": viewers}


# ---------- the graph answer ----------
def graph_answer(price: str, as_of: str, tenant: str) -> dict:
    from services.devtoken import mint
    base = os.environ.get("CF_GATEWAY_URL", "http://127.0.0.1:8090").rstrip("/")
    req = urllib.request.Request(f"{base}/incidents/{price}/impact?asOf={as_of}",
                                 headers={"Authorization": f"Bearer {mint('data_platform', tenant)}"})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise BaselineError(f"gateway: HTTP {e.code} {e.read()[:300].decode(errors='replace')}") from e
    except (OSError, http.client.HTTPException) as e:  # refused, reset, timed out, or not an HTTP server
        raise BaselineError(f"gateway unreachable at {base} ({getattr(e, 'reason', e)}); run make up") from e
    return {"ms": _ms(t0), "calls": 1, "body": body}


def dependencies(g: dict) -> dict[str, dict[str, object]]:
    """Every dependency in the graph answer, by kind, with the value the baseline has to match."""
    adv = g["advisers"]
    return {
        "money": {**{f"portfolio:{p['portfolioId']}": p["deltaMinor"] for p in g["byPortfolio"]},
                  **{f"client:{c['clientAccountId']}": c["deltaMinor"] for c in g["byClientAccount"]}},
        "lineage": {x: True for x in g["lineage"]["path"]},
        "reports": {r["reportId"]: True for r in g["reports"]},
        "owners": dict(g["owners"]),
        "reportCoverage": {f"{r['reportId']}>{x}": True for r in g["reports"] for x in r["affectedCoverage"]},
        "advisers": {**{f"now:{a['principalId']}": sorted(a["portfolios"]) for a in adv["authorized"]},
                     **{f"windowOnly:{a['principalId']}": sorted(a["portfolios"]) for a in adv["exposureWindowOnly"]}},
    }


def baseline_found(fed: dict, cat: dict, ent: dict) -> dict[str, dict[str, object]]:
    now: dict[str, list[str]] = {}
    for p, users in ent["viewers"].items():
        for u in users:
            now.setdefault(f"now:{u}", []).append(p)
    lineage = cat["datasets"] + cat["pipelines"]
    return {
        "money": {**{f"portfolio:{k}": v for k, v in fed["byPortfolioMinor"].items()},
                  **{f"client:{k}": v for k, v in fed["byClientAccountMinor"].items()}},
        "lineage": {x: True for x in lineage},
        "reports": {r: True for r in cat["reports"]},
        "owners": cat["owners"],
        # neither the catalog search nor the federated query says which affected records a report shows
        "reportCoverage": {},
        # ListUsers answers for one instant; it cannot say who could see the figures while the bad price was live
        "advisers": {k: sorted(v) for k, v in now.items()},
    }


def compare(graph: dict, base: dict) -> dict:
    out, found_all, total_all = {}, 0, 0
    for kind, items in graph.items():
        got = base.get(kind, {})
        found = sorted(k for k, v in items.items() if k in got and got[k] == v)
        missed = sorted(k for k in items if k not in found)
        extra = sorted(k for k in got if k not in items)
        out[kind] = {"total": len(items), "found": found, "missed": missed, "notInGraphAnswer": extra}
        found_all += len(found)
        total_all += len(items)
    out["overall"] = {"found": found_all, "total": total_all,
                      "ratio": round(found_all / total_all, 3) if total_all else None}
    return out


def run(run_id: str, tenant: str = "N", price: str = "PX7", as_of: str = AS_OF, write: bool = True) -> dict:
    assert_run_id(run_id)
    fed = federated_query(run_id, tenant, price)
    cat = catalog_search(run_id, tenant, fed["datasetId"] or "prices_eod")
    ent = entitlement_checks(run_id, tenant, sorted(fed["byPortfolioMinor"]), as_of)
    g = graph_answer(price, as_of, tenant)
    deps = compare(dependencies(g["body"]), baseline_found(fed, cat, ent))
    out = {
        "run": run_id, "tenant": tenant, "priceId": price, "asOf": as_of,
        "baseline": {"federatedQuery": fed, "catalogSearch": cat, "entitlementChecks": ent,
                     "ms": round(fed["ms"] + cat["ms"] + ent["ms"], 1),
                     "calls": fed["queries"] + cat["calls"] + ent["calls"],
                     "note": "three answers in three tools; joining them (which report shows which affected "
                             "record, who saw it while the price was wrong) is left to a person"},
        "graph": {"ms": g["ms"], "calls": g["calls"], "requestId": g["body"].get("requestId"),
                  "evidenceIds": g["body"].get("evidenceIds")},
        "dependencyCoverage": deps,
    }
    if write:
        p = ROOT / "evidence/runs" / run_id / f"f-baseline-{price}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, indent=2, default=str) + "\n")
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--tenant", default="N")
    ap.add_argument("--price", default="PX7")
    ap.add_argument("--as-of", default=AS_OF)
    a = ap.parse_args(argv)
    try:
        out = run(a.run, a.tenant, a.price, a.as_of)
    except (BaselineError, fga.FgaError) as e:
        print(f"baseline: {e}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
