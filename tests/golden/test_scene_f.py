"""Architecture F: pricing incident impact (README architecture F, adapters T77, T79, T80).

Through the gateway (make up: gateway + OpenFGA): GET /incidents/PX7/impact returns the answer key; other personas
are refused; a price with no correction known yet is a 404. OpenFGA decides access: a candidate path the graph holds
but OpenFGA denies is never shown, whether the tuple was deleted before or after the graph copy was synced.
With Trino (make up PROFILE=flagship) the federated read builds the same graph as the local files apart from
sourceCatalog. With DataHub (make datahub-up) the catalog round trip, soft deletes, lineage and owner changes.
"""

import json
import os
import time
import urllib.error
import urllib.request

import pytest

from adapters.T77_trino import federation
from adapters.T79_datahub import catalog
from adapters.T80_openfga import fga
from graph.tools import run_tool
from jobs.f_impact import valuation
from services.devtoken import mint
from tests.golden.conftest import ANSWERS, RUN, q, reseed

pytestmark = pytest.mark.neo4j
BASE = os.environ.get("CF_GATEWAY_URL", "http://127.0.0.1:8090")
AS_OF = "2026-06-02T12:00:00Z"
KEY = ANSWERS["F"]


def impact(price="PX7", as_of=AS_OF, persona="data_platform", tenant="N"):
    req = urllib.request.Request(f"{BASE}/incidents/{price}/impact?asOf={as_of}",
                                 headers={"Authorization": f"Bearer {mint(persona, tenant)}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


@pytest.fixture(scope="module")
def gateway(db):
    try:
        status, body = impact()
    except OSError as e:
        pytest.skip(f"gateway not reachable at {BASE} ({e}); run `make up`")
    if status == 503:
        pytest.skip(f"OpenFGA not reachable from the gateway: {body}; run `make up`")
    assert status == 200, body
    return body


@pytest.fixture
def restore_after(db):
    """For tests that change OpenFGA, DataHub or the graph: put the run back afterwards."""
    yield
    reseed()


def advisers(body):
    a = body["advisers"]
    return ({x["principalId"] for x in a["authorized"]}, {x["principalId"] for x in a["exposureWindowOnly"]})


# ---------- the answer ----------
def test_answer_key(gateway):
    b = gateway
    assert b["ontologyVersion"] == "0.8.0" and b["currency"] == KEY["currency"] == "USD"
    assert b["securityId"] == KEY["security"] and b["incidentId"] == "PX7:v1-v2"
    assert b["overstatementMinor"] == KEY["overstatementMinor"]
    assert {p["portfolioId"]: p["deltaMinor"] for p in b["byPortfolio"]} == KEY["byPortfolioMinor"]
    assert {c["clientAccountId"]: c["deltaMinor"] for c in b["byClientAccount"]} == KEY["byClientAccountMinor"]
    assert b["lineage"]["path"] == KEY["lineage"]
    assert [r["reportId"] for r in b["reports"]] == KEY["reports"]
    assert b["owners"] == KEY["owners"]
    now, window = advisers(b)
    assert sorted(now) == KEY["advisersCurrent"] and sorted(window) == KEY["advisersExposureWindowOnly"]
    assert not (now | window) & set(KEY["advisersNever"])
    assert b["exclusions"] == {"deltasNotLanded": 0, "candidatesDeniedByOpenFGA": 0}


def test_money_reconciles_and_is_recorded_not_recomputed(gateway):
    b = gateway
    assert sum(p["deltaMinor"] for p in b["byPortfolio"]) == b["overstatementMinor"]
    rec = {r["portfolioId"]: r for r in b["reconciliation"]}
    assert rec["FUND2"]["allocatedToClientsMinor"] == rec["FUND2"]["portfolioDeltaMinor"]
    assert rec["FUND1"]["unallocatedMinor"] == KEY["byPortfolioMinor"]["FUND1"]  # FUND1 backs no client account
    assert b["calculation"]["where"].startswith("jobs/f_impact/valuation.py")


def test_paths_explain_each_adviser(gateway):
    by = {a["principalId"]: a for a in gateway["advisers"]["authorized"] + gateway["advisers"]["exposureWindowOnly"]}
    u1, u2, u3 = (by[u]["paths"][0] for u in ("U1", "U2", "U3"))
    assert u1["viaTeam"] == "T1" and u1["tupleIds"] == ["user:U1|member|team:T1",
                                                        "team:T1#member|adviser|portfolio:FUND2"]
    assert u2["relation"] == "delegate" and u2["delegatedBy"] == "U1"
    assert u3["validUntil"] == "2026-06-01T08:00:00Z" and not u3["allowedAtAsOf"]
    assert by["U3"]["notify"] is False and by["U1"]["notify"] is True


def test_each_report_names_the_affected_records_it_shows(gateway):
    cov = {r["reportId"]: r["affectedCoverage"] for r in gateway["reports"]}
    assert cov == {"R1": ["FUND1", "FUND2"], "R2": ["CA1", "CA2"]}


@pytest.mark.parametrize("persona", ["fraud_analyst", "credit_analyst", "portfolio_risk", "research"])
def test_other_personas_are_refused(gateway, persona):
    status, body = impact(persona=persona)
    assert status == 403, body
    assert "deltaMinor" not in json.dumps(body)


def test_no_correction_known_yet(gateway):
    assert impact(as_of="2026-06-02T08:00:00Z") == (404, {"error": "no_correction",
                                                           "message": "no correction of PX7 known by "
                                                                      "2026-06-02T08:00:00Z"})
    assert impact(as_of="2026-05-01T00:00:00Z")[1]["error"] == "no_price"
    assert impact(price="PX9")[1]["error"] == "no_price"
    assert impact(as_of="junk")[0] == 400


def test_other_tenant_sees_nothing(gateway):
    assert impact(tenant="T")[1].get("error") == "no_price"


# ---------- OpenFGA decides ----------
def _store():
    c = fga.Fga()
    store = next(s["id"] for s in c.stores() if s["name"] == fga.store_name(RUN, "N"))
    return c, store, c.latest_model(store)["id"]


def test_graph_path_openfga_denies_is_not_shown(gateway, restore_after):
    """Team membership revoked in OpenFGA, graph copy not yet synced: the graph still proposes U1, OpenFGA denies."""
    c, store, model = _store()
    c.write(store, model, deletes=[{"user": "user:U1", "relation": "member", "object": "team:T1"}])
    status, b = impact()
    assert status == 200
    now, window = advisers(b)
    assert "U1" not in now | window
    assert "U2" in now  # the delegation U1 granted is its own tuple
    assert b["exclusions"]["candidatesDeniedByOpenFGA"] >= 1
    assert "user:U1|member|team:T1" not in json.dumps(b["advisers"])


def test_revocation_synced_closes_the_copy_and_check_denies(db, gateway, restore_after):
    c, store, model = _store()
    c.write(store, model, deletes=[{"user": "user:U2", "relation": "delegate", "object": "portfolio:FUND2"}])
    rep = fga.sync(RUN)["N"]
    assert rep["closed"] == 1
    drv, name = db[0], db[1]
    with drv.session(database=name) as s:
        open_ids = {r["sourceId"] for r in run_tool(s, "fga_tuples_open", tenant="N", storeId=store)}
    assert "user:U2|delegate|portfolio:FUND2" not in open_ids
    assert not c.check(store, model, "user:U2", "viewer", "portfolio:FUND2", AS_OF)
    status, b = impact()
    assert status == 200
    now, window = advisers(b)
    assert "U2" not in now | window and {"U1"} <= now


# ---------- recorded valuation ----------
def test_valuation_rerun_replaces_the_recorded_deltas(gateway, session):
    first = run_tool(session, "valuation_deltas", tenant="N", incidentId="PX7:v1-v2")
    valuation.run(RUN, "N", "PX7", write=False)
    again = run_tool(session, "valuation_deltas", tenant="N", incidentId="PX7:v1-v2")
    key = sorted((d["targetType"], d["targetId"], d["deltaMinor"]) for d in first)
    assert len(again) == len(first) == 4
    assert sorted((d["targetType"], d["targetId"], d["deltaMinor"]) for d in again) == key


# ---------- T77 Trino ----------
FED_Q = """
MATCH (n) WHERE n.tenant = 'N' AND n.run = $run
  AND (n:Price OR n:ClientAccount OR (n:Position AND n.sourceId ENDS WITH ':S7'))
RETURN labels(n)[0] AS label, properties(n) AS props ORDER BY label, n.sourceId, n.version
"""
BACKS_Q = """
MATCH (:Portfolio {tenant: 'N'})-[b:BACKS]->(:ClientAccount) WHERE b.run = $run
RETURN 'BACKS' AS label, properties(b) AS props ORDER BY b.sourceId
"""


def _fed_snapshot(db):
    rows = q(db, FED_Q, run=RUN) + q(db, BACKS_Q, run=RUN)
    return [json.dumps({k: str(v) for k, v in r["props"].items() if k != "sourceCatalog"}, sort_keys=True)
            for r in rows], [(r["label"], r["props"].get("sourceCatalog")) for r in rows]


def test_trino_federation_builds_the_same_graph(db, restore_after):
    try:
        federation.query("SELECT 1")
    except federation.FederationError as e:
        pytest.skip(f"Trino not running ({e}); run make up PROFILE=flagship")
    local, local_cats = _fed_snapshot(db)
    assert {c for _, c in local_cats} == {None}
    assert {lb for lb, _ in local_cats} == {"BACKS", "ClientAccount", "Position", "Price"}
    out = federation.federate(RUN, write_evidence=False)
    assert out["reconciliation"]["ok"]
    fed, cats = _fed_snapshot(db)
    assert fed == local
    sid = out["icebergSnapshotId"]
    want = {"Position": f"lake.holdings.positions@{sid}", "Price": "pg.f_sources.prices",
            "BACKS": "pg.f_sources.backs", "ClientAccount": None}  # client accounts carry no catalog stamp
    assert all(c == want[lb] for lb, c in cats)


# ---------- T79 DataHub ----------
CAT_Q = """
MATCH (n {tenant: 'N'}) WHERE n:Dataset OR n:Pipeline OR n:Report OR n:Team
RETURN labels(n)[0] AS label, properties(n) AS props ORDER BY label, n.id
"""
CAT_R = """
MATCH (a {tenant: 'N'})-[e:INPUT_TO|PRODUCES|FEEDS|COVERS|OWNED_BY]->(b) WHERE e.tenant = 'N'
RETURN type(e) AS type, a.id AS a, b.id AS b, properties(e) AS props ORDER BY type, e.sourceId, e.version
"""
T1 = "2026-06-10T00:00:00Z"


def _catalog_snapshot(db):
    return [json.dumps(r, sort_keys=True, default=str) for r in q(db, CAT_Q) + q(db, CAT_R)]


@pytest.fixture
def datahub(db):
    try:
        dh = catalog.DataHub(timeout=10)
        dh.search(catalog.namespace(RUN, "N"))
    except catalog.CatalogError as e:
        pytest.skip(f"DataHub not running ({e}); run make datahub-up")
    catalog.reset(RUN, dh)
    yield dh
    catalog.reset(RUN, dh)


def _wait(cond, what, timeout=60.0):
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            raise AssertionError(f"DataHub did not show {what} within {timeout}s")
        time.sleep(1.0)


def test_datahub_round_trip_soft_delete_and_changes(db, datahub, restore_after):
    dh, ns = datahub, catalog.namespace(RUN, "N")
    pub = catalog.publish(RUN, dh)["N"]
    assert pub["indexed"] == pub["entities"] == 9

    # 1. the import reproduces the file-loaded catalog exactly
    before = _catalog_snapshot(db)
    rep = catalog.import_catalog(RUN, dh, at="2026-06-05T00:00:00Z", write_evidence=False)["tenants"]["N"]
    assert rep["accepted"] == 0 and rep["duplicate"] == 17
    assert rep["retracted"]["entities"] == rep["retracted"]["edges"] == []
    assert _catalog_snapshot(db) == before
    assert rep["fields"] > 0 and rep["coverage"]["columnLevelLineage"]["ratio"] == 0.0
    assert {k: v for k, v in rep["gaps"].items() if v} == {"columnLevelLineage": ["valuation_daily"]}

    # 2. R1 soft-deleted, R2 rewired to read prices_eod directly and handed to another team
    r1, r2 = catalog.dashboard_urn(ns, "R1"), catalog.dashboard_urn(ns, "R2")
    catalog.soft_delete(dh, "dashboard", r1)
    info = next(v for _, u, a, v in catalog.proposals(catalog.Ontology.load().validate(), ns,
                                                      catalog._run_rows(RUN)["N"])
                if u == r2 and a == "dashboardInfo")
    dh.ingest("dashboard", r2, "dashboardInfo",
              {**info, "datasetEdges": [{"destinationUrn": catalog.dataset_urn(ns, "prices_eod")}]})
    dh.ingest("dashboard", r2, "ownership", catalog._owners(ns, "TM-FUNDOPS"))
    catalog.wait_indexed(dh, ns, set(), 60, gone={r1})
    _wait(lambda: [x["entity"]["urn"] for x in catalog.fetch(dh, r2)["relationships"]["relationships"]]
          == [catalog.dataset_urn(ns, "prices_eod")], "R2's new upstream")

    rep = catalog.import_catalog(RUN, dh, at=T1, write_evidence=False)["tenants"]["N"]
    ret = rep["retracted"]
    assert ret["entities"] == ["R1"] and ret["why"] == {"R1": "softDeleted"}
    assert set(ret["edges"]) == {"R1", "R1>FUND1", "R1>FUND2", "positions_valued>R1", "positions_valued>R2", "R2"}
    assert rep["ownerChanges"] == ["R2"]

    drv, name = db[0], db[1]
    with drv.session(database=name) as s:
        later = run_tool(s, "reports_downstream", tenant="N", datasetIds=["prices_eod", "positions_valued"],
                         asOf="2026-06-11T00:00:00Z")
        earlier = run_tool(s, "reports_downstream", tenant="N", datasetIds=["prices_eod", "positions_valued"],
                           asOf=AS_OF)
    assert [(r["reportId"], r["fedBy"], r["ownerTeamId"]) for r in later] == [("R2", ["prices_eod"], "TM-FUNDOPS")]
    assert [(r["reportId"], r["fedBy"], r["ownerTeamId"]) for r in earlier] == [
        ("R1", ["positions_valued"], "TM-FUNDOPS"), ("R2", ["positions_valued"], "TM-CLIENT")]

    # 3. the incident as of June 2 is unchanged: retraction is history, not deletion
    status, b = impact()
    assert status == 200 and [r["reportId"] for r in b["reports"]] == KEY["reports"]

    # 4. R1 restored in DataHub: the next import reopens it
    catalog.soft_delete(dh, "dashboard", r1, removed=False)
    catalog.wait_indexed(dh, ns, {r1}, 60)
    rep = catalog.import_catalog(RUN, dh, at="2026-06-12T00:00:00Z", write_evidence=False)["tenants"]["N"]
    assert rep["retracted"]["entities"] == []
    assert q(db, "MATCH (r:Report {tenant: 'N', id: 'R1'}) RETURN r.effectiveTo AS t") == [{"t": None}]
