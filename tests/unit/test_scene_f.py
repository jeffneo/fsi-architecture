"""Architecture F pieces that need no services: valuation arithmetic, OpenFGA tuple mapping, DataHub catalog mapping and
coverage gaps, and the baseline's dependency comparison."""

import pytest

from adapters.T79_datahub import catalog
from adapters.T80_openfga import fga
from graph.ontology import Ontology
from jobs.f_impact import baseline, valuation


def _versions(bad=1250000, good=1000000, bad_scale=4, good_scale=4, currency="USD"):
    base = {"priceId": "PX7", "securityId": "S7", "currency": currency, "datasetId": "prices_eod",
            "effectiveFrom": "2026-06-01T00:00:00Z"}
    return [{**base, "version": 1, "priceMinor": bad, "priceScale": bad_scale, "observedAt": "2026-06-01T06:00:00Z",
             "supersedesVersion": None},
            {**base, "version": 2, "priceMinor": good, "priceScale": good_scale,
             "observedAt": "2026-06-02T09:00:00Z", "supersedesVersion": 1}]


def _pos(pid, units, clients=(), currency="USD", snapshot="H7"):
    return {"positionId": f"{snapshot}:{pid}:S7", "portfolioId": pid, "units": units, "currency": currency,
            "snapshotId": snapshot, "clients": [{"clientAccountId": c, "shareBps": b} for c, b in clients]}


# ---------- valuation ----------
def test_fixture_numbers():
    out = valuation.compute(_versions(), [_pos("FUND1", 600000), _pos("FUND2", 400000, [("CA1", 5000), ("CA2", 5000)])])
    assert out["overstatementMinor"] == 2_500_000_000
    assert {p["portfolioId"]: p["deltaMinor"] for p in out["portfolios"]} == {"FUND1": 1_500_000_000,
                                                                              "FUND2": 1_000_000_000}
    assert {c["clientAccountId"]: c["deltaMinor"] for c in out["clientAccounts"]} == {"CA1": 500_000_000,
                                                                                      "CA2": 500_000_000}
    assert out["incidentId"] == "PX7:v1-v2" and out["window"] == {"from": "2026-06-01T06:00:00Z",
                                                                  "to": "2026-06-02T09:00:00Z"}


@pytest.mark.parametrize("units,expected", [(1, 0), (3, 2), (5, 2), (7, 4)])
def test_half_even_rounding_to_minor_units(units, expected):
    # difference 0.005 USD per unit at scale 4 (50 / 10^4): units x 0.5 cent, ties to even
    out = valuation.compute(_versions(bad=1000050, good=1000000), [_pos("F", units)])
    assert out["portfolios"][0]["deltaMinor"] == expected


def test_versions_at_different_scales():
    # 125.00 at scale 2 against 100.0000 at scale 4: 25.00 USD per unit
    out = valuation.compute(_versions(bad=12500, good=1000000, bad_scale=2, good_scale=4), [_pos("F", 2)])
    assert out["portfolios"][0]["deltaMinor"] == 5000
    assert out["priceDifference"] == {"minor": 250000, "scale": 4}


def test_correction_downwards_is_negative():
    out = valuation.compute(_versions(bad=1000000, good=1250000), [_pos("F", 4)])
    assert out["overstatementMinor"] == -10000


def test_client_share_rounds_half_even():
    out = valuation.compute(_versions(bad=1000300, good=1000000), [_pos("F", 1, [("C1", 5000), ("C2", 5000)])])
    assert out["portfolios"][0]["deltaMinor"] == 3
    assert [c["deltaMinor"] for c in out["clientAccounts"]] == [2, 2]  # 1.5 -> 2 each, ties to even


def test_refusals():
    with pytest.raises(valuation.ValuationError, match="exponent"):
        valuation.compute(_versions(currency="XAU"), [_pos("F", 1, currency="XAU")])
    with pytest.raises(valuation.ValuationError, match="position"):
        valuation.compute(_versions(), [_pos("F", 1, currency="EUR")])
    with pytest.raises(valuation.ValuationError, match="above 10000"):
        valuation.compute(_versions(), [_pos("F", 1, [("C1", 6000), ("C2", 5000)])])
    with pytest.raises(valuation.ValuationError, match="more than one snapshot"):
        valuation.compute(_versions(), [_pos("F", 1), _pos("G", 1, snapshot="H8")])
    with pytest.raises(valuation.ValuationError, match="no correction"):
        valuation.compute(_versions()[:1], [_pos("F", 1)])


# ---------- OpenFGA mapping ----------
def test_tuple_round_trip_keeps_window_and_ids():
    row = {"sourceId": "user:U3|adviser|portfolio:FUND2", "writtenAt": "2026-01-01T00:00:00Z",
           "deletedAt": "2026-06-01T08:00:00Z"}
    t = fga.tuple_from_row(row)
    assert t["condition"] == {"name": "in_window", "context": {"from": "2026-01-01T00:00:00Z",
                                                               "until": "2026-06-01T08:00:00Z"}}
    table, back = fga.row_from_tuple({"key": t, "timestamp": "2026-12-01T00:00:00.123Z"}, tenant="N", run="demo42",
                                     store="S", model="M", delegated={})
    assert table == "fga_tuples_portfolio"
    assert (back["subjectId"], back["relation"], back["objectId"]) == ("U3", "adviser", "FUND2")
    assert (back["writtenAt"], back["deletedAt"], back["effectiveTo"]) == ("2026-01-01T00:00:00Z",
                                                                            "2026-06-01T08:00:00Z",
                                                                            "2026-06-01T08:00:00Z")


def test_open_grant_and_team_userset():
    t = fga.tuple_from_row({"sourceId": "team:T1#member|adviser|portfolio:FUND2", "writtenAt": "2026-01-01T00:00:00Z"})
    assert t["condition"]["context"]["until"] == fga.OPEN
    _, row = fga.row_from_tuple({"key": t}, tenant="N", run="r", store="S", model="M",
                                delegated={"team:T1#member|adviser|portfolio:FUND2": "U9"})
    assert (row["subjectId"], row["subjectRelation"], row["deletedAt"], row["delegatedBy"]) == ("T1", "member", None,
                                                                                               "U9")


def test_model_comparison_ignores_defaults():
    assert fga._norm({"a": 1, "b": "", "c": {"d": None, "e": []}, "f": [{"g": {}}]}) == {"a": 1, "f": [{}]}
    assert fga.store_name("demo42", "N") == "cf-demo42-N"
    assert "_comment" not in fga.model_doc()


# ---------- DataHub mapping ----------
NS = catalog.namespace("demo42", "N")


def test_urns_round_trip_and_stay_in_the_namespace():
    for make, i in ((catalog.team_urn, "TM-X"), (catalog.dataset_urn, "prices_eod"), (catalog.job_urn, "job_1"),
                    (catalog.dashboard_urn, "R1")):
        assert catalog.local_id(NS, make(NS, i)) == i
    assert catalog.local_id(NS, catalog.dataset_urn("cf_other_n", "prices_eod")) is None
    assert catalog.local_id(NS, "urn:li:dataset:(urn:li:dataPlatform:hive,elsewhere.t,PROD)") is None


def _ent(urn, name, props=None, owners=(), **extra):
    return {"urn": urn, "status": None,
            "properties": {"name": name, "customProperties": [{"key": k, "value": v} for k, v in (props or {}).items()]},
            "ownership": {"owners": [{"owner": {"urn": o}} for o in owners]}, **extra}


def test_rows_from_catalog_and_gaps():
    ds = catalog.dataset_urn
    stamp = {"cf.version": "1", "cf.observedAt": "2026-01-01T00:00:00Z", "cf.effectiveFrom": "2026-01-01T00:00:00Z"}
    entities = {
        catalog.team_urn(NS, "TM-A"): {"urn": catalog.team_urn(NS, "TM-A"), "properties": {"displayName": "A"}},
        ds(NS, "a"): _ent(ds(NS, "a"), "a", stamp, [catalog.team_urn(NS, "TM-A")],
                          schemaMetadata={"fields": [{"fieldPath": "x"}]}),
        ds(NS, "b"): _ent(ds(NS, "b"), "b", None, ["urn:li:corpuser:someone"]),
        catalog.job_urn(NS, "j"): _ent(catalog.job_urn(NS, "j"), "j", stamp, inputOutput={
            "inputDatasets": [{"urn": ds(NS, "a")}, {"urn": ds("elsewhere", "z")}],
            "outputDatasets": [{"urn": ds(NS, "b")}], "fineGrainedLineages": None}),
        catalog.dashboard_urn(NS, "R"): _ent(catalog.dashboard_urn(NS, "R"), "Report", {"coversPortfolios": "P1,P2"},
                                             [catalog.team_urn(NS, "TM-A")],
                                             relationships={"relationships": [{"entity": {"urn": ds(NS, "b")}}]}),
        catalog.dashboard_urn(NS, "Q"): _ent(catalog.dashboard_urn(NS, "Q"), "Q"),
    }
    rows, gaps = catalog.rows_from_catalog(NS, "N", "demo42", entities, "2026-06-10T00:00:00Z")
    assert [r["id"] for r in rows["datasets"]] == ["a", "b"]
    a, b = rows["datasets"]
    assert (a["ownerTeamId"], a["observedAt"], b["ownerTeamId"], b["observedAt"]) == (
        "TM-A", "2026-01-01T00:00:00Z", "", "2026-06-10T00:00:00Z")
    assert [r["sourceId"] for r in rows["pipeline_inputs"]] == ["a>j"]
    assert [r["sourceId"] for r in rows["pipeline_outputs"]] == ["j>b"]
    assert [r["sourceId"] for r in rows["report_feeds"]] == ["b>R"]
    assert [r["sourceId"] for r in rows["report_portfolios"]] == ["R>P1", "R>P2"]
    assert gaps["columnLevelLineage"] == ["j"]
    assert gaps["datasetsWithoutSchema"] == ["b"]
    assert gaps["datasetsWithoutOwner"] == ["b"]
    assert gaps["ownersNotTeams"] == [{"entity": "b", "owners": ["urn:li:corpuser:someone"]}]
    assert gaps["reportsWithoutOwner"] == ["Q"]
    assert gaps["reportsWithoutUpstream"] == ["Q"] and gaps["reportsWithoutCoverage"] == ["Q"]
    assert gaps["lineageOutsideCatalog"] == [{"pipeline": "j", "dataset": ds("elsewhere", "z")}]
    cov = catalog.coverage(rows, gaps)
    assert cov["columnLevelLineage"] == {"have": 0, "total": 1, "ratio": 0.0}
    assert cov["reportUpstreams"] == {"have": 1, "total": 2, "ratio": 0.5}


def test_proposals_cover_every_fixture_catalog_row():
    rows = {
        "teams": [{"id": "TM-A", "name": "A"}],
        "datasets": [{"id": "prices_eod", "name": "prices_eod", "ownerTeamId": "TM-A", "version": "1",
                      "observedAt": "t", "effectiveFrom": "t"}],
        "pipelines": [{"id": "j", "name": "j", "version": "1", "observedAt": "t", "effectiveFrom": "t"}],
        "pipeline_inputs": [{"pipelineId": "j", "datasetId": "prices_eod"}],
        "reports": [{"id": "R", "name": "R", "ownerTeamId": "TM-A", "version": "1", "observedAt": "t",
                     "effectiveFrom": "t"}],
        "report_feeds": [{"reportId": "R", "datasetId": "prices_eod"}],
        "report_clients": [{"reportId": "R", "clientAccountId": "CA1"}],
    }
    props = catalog.proposals(Ontology.load().validate(), NS, rows)
    by = {(u, a): v for _, u, a, v in props}
    info = by[(catalog.dashboard_urn(NS, "R"), "dashboardInfo")]
    assert info["datasetEdges"] == [{"destinationUrn": catalog.dataset_urn(NS, "prices_eod")}]
    assert info["customProperties"]["coversClientAccounts"] == "CA1"
    assert by[(catalog.job_urn(NS, "j"), "dataJobInputOutput")]["inputDatasets"] == [
        catalog.dataset_urn(NS, "prices_eod")]
    fields = by[(catalog.dataset_urn(NS, "prices_eod"), "schemaMetadata")]["fields"]
    assert {"priceMinor", "priceScale", "currency"} <= {f["fieldPath"] for f in fields}
    assert props[0][0] == "corpGroup"  # owners first


# ---------- baseline comparison ----------
def test_compare_counts_value_mismatches_as_missed():
    graph = {"money": {"portfolio:F": 10, "client:C": 5}, "advisers": {"now:U1": ["F"], "windowOnly:U3": ["F"]}}
    base = {"money": {"portfolio:F": 10, "client:C": 4}, "advisers": {"now:U1": ["F"], "now:U9": ["F"]}}
    out = baseline.compare(graph, base)
    assert out["money"]["missed"] == ["client:C"]
    assert out["advisers"]["missed"] == ["windowOnly:U3"] and out["advisers"]["notInGraphAnswer"] == ["now:U9"]
    assert out["overall"] == {"found": 2, "total": 4, "ratio": 0.5}
