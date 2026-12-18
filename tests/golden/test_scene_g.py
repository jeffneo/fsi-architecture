"""Architecture G against the live stack: two business definitions of control loaded from their Ossie documents, the B
correction applied, and every answer that depends on the definition recomputed under both.

As of June 3 B, C and E move and A, D and F do not; on June 1 nothing moves (both 50%). The external metric, computed
through the dbt MetricFlow converter outside Neo4j, equals the graph for both definitions and both dates. Every answer
states the definition it used, the approved one is the default, and a definition that is not loaded is refused."""

import os

import pytest

from adapters.T07_postgresql import sync
from adapters.T82_ossie import bridge, documents, rules
from graph.ontology import Ontology
from graph.tools import run_tool
from jobs.g_definition import baseline
from services import definitions
from services.devtoken import mint
from services.exposure.exposure import exposure
from services.ownership.control import control
from tests.golden.conftest import ANSWERS, RUN, reseed
from tests.golden.test_gateway import call

pytestmark = pytest.mark.neo4j
G = ANSWERS["G"]
JUNE1, JUNE3 = "2026-06-01T12:00:00Z", "2026-06-03T00:00:00Z"
V1, V2 = "cf-control@1", "cf-control@2"
WHY = "Why did Atlas exceed 40% on June 1?"
BASE = os.environ.get("CF_GATEWAY_URL", "http://127.0.0.1:8090")


@pytest.fixture(scope="module")
def corrected(db):
    """The tiny fixture with the B correction applied (README 'Ontology fixture'); the run is restored afterwards."""
    sync.correct(RUN, "b-correction")
    assert sync.apply(RUN)["accepted"] == 1
    yield
    reseed()


@pytest.fixture(scope="module")
def gateway(corrected):
    try:
        status, _ = call("/health")
    except OSError as e:
        pytest.skip(f"gateway not reachable at {BASE} ({e}); run `make up`")
    assert status == 200


def groups(e):
    return {g["groupId"]: g["bps"] for g in e["groups"]}


# ---------- the definitions in the graph ----------
def test_both_definitions_are_loaded_from_their_ossie_documents(corrected, session):
    rows = {r["definitionId"]: r for r in definitions.available(session, "N", JUNE3)}
    assert {k: r["status"] for k, r in rows.items()} == {V1: "approved", V2: "proposed"}
    for v in documents.all_versions().values():
        r = rows[v.definition_id]
        assert (r["contentHash"], r["controlRule"]) == (v.content_hash, rules.from_version(v).rule)
    assert definitions.resolve(session, "N", JUNE3)["definitionId"] == V1  # unasked: the approved one


# ---------- B and C move as of June 3, not on June 1 ----------
def test_group_exposure_moves_with_the_definition_on_june_3(corrected, session):
    want = G["asOf_2026-06-03_withCorrection"]
    e1, e2 = (exposure(session, "N", "FUND1", JUNE3, definition=d) for d in (V1, V2))
    assert groups(e1)["AT"] == want["v1GroupAtlasBps"]
    assert [(d["groupId"], d["bps"]) for d in e1["disputed"]] == [("AT", want["v1DisputedBps"])]
    assert groups(e2)["AT"] == want["v2GroupAtlasBps"] and e2["disputed"] == []
    assert (e1["definition"]["definitionId"], e2["definition"]["definitionId"]) == (V1, V2)
    assert e1["totalMinor"] == e2["totalMinor"]  # only the grouping moved


def test_on_june_1_both_definitions_give_50_percent(corrected, session):
    want = G["asOf_2026-06-01"]
    assert groups(exposure(session, "N", "FUND1", JUNE1, definition=V1))["AT"] == want["v1GroupAtlasBps"]
    assert groups(exposure(session, "N", "FUND1", JUNE1, definition=V2))["AT"] == want["v2GroupAtlasBps"]


def test_control_paths_move_but_the_evidence_does_not(corrected, session):
    b1, b2 = (control(session, "N", "CO", JUNE3, definition=d) for d in (V1, V2))
    assert ["AT", "BR", "CO"] in b2["controlPaths"] and ["AT", "BR", "CO"] not in b1["controlPaths"]
    assert b1["controlPaths"] == b1["verifiedControlPaths"]  # cf-control@1 is verified control
    for k in ("verifiedControlPaths", "disputedLinks", "indirectInterest", "evidenceIds"):
        assert b1[k] == b2[k], k  # a definition changes what counts as control, never the evidence


@pytest.mark.parametrize("as_of", [JUNE1, JUNE3])
def test_each_versions_literal_query_equals_the_dispatching_tool(corrected, session, as_of):
    snap = run_tool(session, "exposure_snapshot", tenant="N", portfolioId="FUND1", asOf=as_of, snapshotId="")[0]
    params = {"tenant": "N", "portfolioId": "FUND1", "snapshotId": snap["snapshotId"], "asOf": as_of}
    for v in documents.all_versions().values():
        query = bridge.group_exposure_query(rules.from_version(v))
        literal = session.execute_read(lambda tx, q=query: tx.run(q, params).data())
        assert literal == run_tool(session, "group_exposure", definitionId=v.definition_id, **params)


# ---------- outside Neo4j ----------
@pytest.mark.parametrize("as_of,key", [(JUNE3, "asOf_2026-06-03_withCorrection"), (JUNE1, "asOf_2026-06-01")])
def test_the_metric_computed_through_metricflow_equals_the_graph(corrected, as_of, key):
    pytest.importorskip("ossie_dbt", reason="needs the ossie extra")
    from adapters.T82_ossie import metric

    rep = metric.compute(RUN, as_of)
    for ver, r in rep["versions"].items():
        assert r["matchesGraph"], (ver, r["groups"], r["graph"]["groups"])
        at = {g["groupId"]: g["bps"] for g in r["groups"]}["AT"]
        assert at == G[key][f"v{ver}GroupAtlasBps"]
        assert any(x["element"] == "disputed weight" for x in r["exclusions"])  # what the metric cannot say


def test_the_manual_change_touches_three_systems_and_disagrees_until_the_last_edit(corrected):
    rep = baseline.run(RUN, JUNE3)
    m = rep["manual"]
    assert rep["definitionMovesFigures"] and rep["reference"]["probeBps"] == 5000
    assert m["steps"][0]["probeBps"] == {"sql": 2000, "bi": 2000, "cypher": 2000}
    assert (m["systemsTouched"], m["ruleOccurrencesEdited"], m["editsUntilConsistent"]) == (3, 4, 4)
    assert m["mismatchedFigures"] == 4 and m["inconsistentStates"] == 3
    # a half-edited Cypher copy (one of its two rule occurrences) still gives the old figure
    assert m["steps"][3]["probeBps"]["cypher"] == 2000 and m["steps"][4]["differFromReference"] == []
    assert rep["ontology"]["systemsTouched"] == 1 and rep["ontology"]["editsUntilConsistent"] == 0


# ---------- through the gateway ----------
def test_ontology_diff_on_june_3_moves_b_c_and_e_only(gateway):
    status, b = call(f"/ontology/diff?from={V1}&to={V2}&asOf={JUNE3}", mint("portfolio_risk", "N"))
    assert status == 200, b
    assert b["moved"] == G["scenesThatMove"] and b["unmoved"] == G["scenesThatMustNotMove"]
    assert [c["name"] for c in b["changes"]["concepts"]] == ["Party.controls"]
    assert b["changes"]["constraints"] == []
    assert [c["name"] for c in b["changes"]["canonicalQueries"]] == ["group_exposure"]
    assert {c["name"] for c in b["changes"]["metrics"]} == {"group_exposure_minor", "ownership.controls"}
    res = {r["scene"]: r for r in b["results"]}
    c_from = {g["groupId"]: g["bps"] for g in res["C"]["from"]["result"]["groups"]}
    c_to = {g["groupId"]: g["bps"] for g in res["C"]["to"]["result"]["groups"]}
    assert (c_from["AT"], c_to["AT"]) == (2000, 5000)
    assert (res["E"]["from"]["stated"]["definitionId"], res["E"]["to"]["stated"]["definitionId"]) == (V1, V2)
    for s in G["scenesThatMustNotMove"]:
        assert res[s]["readsDefinition"] is False and res[s]["toolsReadingDefinition"] == []
    assert b["dependents"]["canonicalTools"] == ["group_exposure", "ownership_paths", "position_group_assignments"]
    assert all(b["exclusions"]["lossyConversions"][d] for d in (V1, V2))  # lossy steps are reported
    assert b["from"]["contentHash"] == documents.all_versions()["1"].content_hash


def test_ontology_diff_on_june_1_moves_nothing(gateway):
    status, b = call(f"/ontology/diff?from={V1}&to={V2}&asOf={JUNE1}", mint("portfolio_risk", "N"))
    assert status == 200 and b["moved"] == [] and len(b["unmoved"]) == 6


def test_scenes_a_d_f_run_no_tool_that_reads_a_definition():
    tools = Ontology.load().doc["extensions"]["tools"]
    reading = {t for t, q in tools.items() if "definitionId" in q["parameters"]}
    assert reading == {"group_exposure", "ownership_paths", "position_group_assignments"}
    for t, q in tools.items():  # and the definition is reachable only through those tools
        if t not in reading and t != "ontology_versions":
            assert "OntologyVersion" not in q["query"], t


def test_the_research_answer_states_the_definition_it_used(gateway):
    tok = mint("research", "N")
    for requested, want, bps in ((None, V1, 2000), (V2, V2, 5000)):
        body = {"question": WHY, "asOf": JUNE3, **({"definition": requested} if requested else {})}
        status, b = call("/research/ask", tok, body)
        assert status == 200 and not b["abstained"], b
        assert b["definition"]["definitionId"] == want and b["definitionUsed"] is True
        assert b["answer"].endswith(f"Definition used: {want} (version {want[-1]}, {b['definition']['status']}): "
                                    f"{b['definition']['summary']}.")
        assert b["calculation"][0]["groupBps"] == bps
    assert "stake above 50% on every hop" in b["answer"]  # the template describes the rule actually applied


def test_the_gateway_matches_the_python_answers_under_both_definitions(gateway, session):
    tok = mint("portfolio_risk", "N")
    for d in (V1, V2):
        status, g = call(f"/portfolios/FUND1/exposure?asOf={JUNE3}&definition={d}", tok)
        py = exposure(session, "N", "FUND1", JUNE3, definition=d)
        assert status == 200 and g["groups"] == py["groups"] and g["definition"] == py["definition"]
        status, g = call(f"/parties/CO/control?asOf={JUNE3}&definition={d}", mint("credit_analyst", "N"))
        py = control(session, "N", "CO", JUNE3, definition=d)
        assert status == 200 and g["controlPaths"] == py["controlPaths"] and g["definition"] == py["definition"]


@pytest.mark.parametrize("path", [f"/portfolios/FUND1/exposure?asOf={JUNE3}", f"/parties/CO/control?asOf={JUNE3}",
                                  f"/ontology/diff?from={V1}&asOf={JUNE3}"])
def test_a_definition_that_is_not_loaded_is_refused(gateway, path):
    persona = "credit_analyst" if "/parties/" in path else "portfolio_risk"
    sep = "&to=" if "/ontology/" in path else "&definition="
    status, b = call(path + sep + "cf-control@9", mint(persona, "N"))
    assert (status, b["error"]) == (404, "unknown_definition")
    status, b = call(path + sep + "cf-control", mint(persona, "N"))
    assert (status, b["error"]) == (400, "bad_definition")
    status, b = call("/research/ask", mint("research", "N"), {"question": WHY, "asOf": JUNE3,
                                                             "definition": "cf-control@9"})
    assert (status, b["error"]) == (404, "unknown_definition")


@pytest.mark.parametrize("persona", ["fraud_analyst", "data_platform"])
def test_personas_without_definitions_may_not_diff(gateway, persona):
    status, b = call(f"/ontology/diff?from={V1}&to={V2}&asOf={JUNE3}", mint(persona, "N"))
    assert (status, b["error"]) == (403, "label_denied")
