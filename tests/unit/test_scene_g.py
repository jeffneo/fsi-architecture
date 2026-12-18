"""Architecture G pieces that need no services: the Ossie documents, the T82 bridge to the graph contract (generated
documents, round trip, in step with the main contract), the definition choice, the external metric's conversion
through MetricFlow (with the ossie extra) and the manual-change baseline's edits."""

import json

import pytest

from adapters.T82_ossie import bridge, documents, rules
from graph.ontology import Ontology
from services import definitions

VS = documents.all_versions()
MAIN = Ontology.load().validate().doc


# ---------- the Ossie documents ----------
def test_both_versions_validate_against_the_pinned_schemas():
    assert sorted(VS) == ["1", "2"]
    for v in VS.values():
        for kind in documents.KINDS:
            assert documents.schema_problems(getattr(v, kind), kind) == [], (v.version, kind)
        assert v.definition_id == f"cf-control@{v.version}" and v.content_hash.startswith("sha256:")


def test_both_versions_are_accepted_by_the_pinned_ossie_sdk():
    pytest.importorskip("ossie", reason="needs the ossie extra")
    for v in VS.values():
        documents.validate_with_sdk(v)


def test_rules_come_from_the_documents_and_equal_the_fixture():
    fx = bridge.fixture_versions()
    for ver, v in VS.items():
        r = rules.from_version(v)
        assert (r.rule, r.threshold_bps) == (fx[ver]["controlRule"], fx[ver]["thresholdBps"])
        assert v.annotations["cf:status"] == fx[ver]["status"]
    assert rules.from_version(VS["1"]).cypher("a") == "a.verifiedControl"
    assert rules.from_version(VS["2"]).cypher("a") == "a.stakeBps > 5000"


@pytest.mark.parametrize("ver", ["1", "2"])
def test_cypher_predicates_read_back_to_the_same_rule(ver):
    r = rules.from_version(VS[ver])
    assert rules.from_cypher(r.cypher("h"), "h") == r


def test_unsupported_rules_are_refused_not_guessed():
    with pytest.raises(rules.UnsupportedRule):
        rules.parse("EXISTS ( OwnershipAssertion.owner(Party) AND OwnershipAssertion.stake >= 2500 )")


def test_the_versions_differ_only_in_the_control_rule():
    d1, d2 = (bridge.definition(VS[v]) for v in ("1", "2"))
    changed = {n for n in set(d1["concepts"]) | set(d2["concepts"]) if d1["concepts"].get(n) != d2["concepts"].get(n)}
    assert changed == {"Party.controls"}
    assert d1["constraints"] == d2["constraints"]
    assert set(d1["canonicalQueries"]) == {"group_exposure"}
    assert {m for m in d1["metrics"] if d1["metrics"][m] != d2["metrics"][m]} == {"group_exposure_minor",
                                                                                  "ownership.controls"}


# ---------- the bridge ----------
@pytest.mark.parametrize("ver", ["1", "2"])
def test_generated_graph_documents_are_valid_and_round_trip(ver):
    doc, excl = bridge.to_t81(VS[ver])
    Ontology(doc).validate()
    assert bridge.from_t81(doc) == bridge.projection(VS[ver])
    assert excl and all(set(e) == {"element", "reason"} for e in excl)  # lossy steps are reported, not hidden


@pytest.mark.parametrize("ver", ["1", "2"])
def test_generated_graph_documents_are_in_step_with_the_main_contract(ver):
    doc, _ = bridge.to_t81(VS[ver])
    for nid, n in doc["nodes"].items():
        m = MAIN["nodes"][nid]
        assert n["labels"] == m["labels"], nid
        assert n["constraints"] == {k: c for k, c in m["constraints"].items() if c["type"] == "KEY"}, nid
        for p, spec in n["properties"].items():
            assert m["properties"][p]["type"] == spec["type"], (nid, p)
            assert not spec.get("must_exist") or m["properties"][p].get("must_exist"), (nid, p)
        assert n.get("reference") == m.get("reference"), nid
    for rid, r in doc["relationships"].items():
        m = MAIN["relationships"][rid]
        assert (r["type"], r["from"], r["to"], r["constraints"]) == (m["type"], m["from"], m["to"],
                                                                      {k: c for k, c in m["constraints"].items()
                                                                       if c["type"] == "KEY"}), rid


def test_the_main_contract_dispatches_on_the_loaded_definition():
    tools = MAIN["extensions"]["tools"]
    gen = bridge.group_exposure_tool(None)
    assert (tools["group_exposure"]["query"], tools["group_exposure"]["description"]) == (gen["query"],
                                                                                         gen["description"])
    for t in ("ownership_paths", "position_group_assignments", "group_exposure"):
        q = tools[t]["query"]
        assert "MATCH (ov:OntologyVersion {tenant: $tenant, id: $definitionId})" in q, t
        assert "definitionId" in tools[t]["parameters"], t
    assert rules.dispatch("a") in tools["group_exposure"]["query"]
    # the literal per-version queries are the dispatch query with the version's predicate
    for v in VS.values():
        lit = bridge.group_exposure_query(rules.from_version(v))
        assert "$definitionId" not in lit and rules.from_version(v).cypher("a") in lit


def test_generated_files_are_fresh():
    for path, data in bridge.files().items():
        assert path.read_text() == data, f"{path} is stale: run make contracts"


def test_definitions_json_carries_what_the_gateway_needs():
    d = json.loads(bridge.DEFINITIONS.read_text())
    assert set(d["probes"]) == {"B", "C", "E"}
    assert d["pin"]["ossie"].startswith("apache/ossie@")
    for ver, v in VS.items():
        g = d["versions"][ver]
        assert (g["definitionId"], g["contentHash"]) == (v.definition_id, v.content_hash)


def test_the_sql_group_view_uses_the_versions_rule():
    assert "WHERE verified_control" in bridge.issuer_group_view(rules.from_version(VS["1"]), "issuer_group_v1")
    assert "WHERE stake_bps > 5000" in bridge.issuer_group_view(rules.from_version(VS["2"]), "issuer_group_v2")


# ---------- which definition ----------
ROWS = [{"definitionId": "cf-control@1", "status": "approved"}, {"definitionId": "cf-control@2", "status": "proposed"}]


def test_unasked_the_approved_definition_applies():
    assert definitions.choose(ROWS, "2026-06-03T00:00:00Z")["definitionId"] == "cf-control@1"


def test_a_named_loaded_definition_is_used():
    assert definitions.choose(ROWS, "2026-06-03T00:00:00Z", "cf-control@2")["definitionId"] == "cf-control@2"


@pytest.mark.parametrize("rows,requested,code", [
    (ROWS, "cf-control@9", "unknown_definition"),
    (ROWS, "cf-control@2 OR 1=1", "bad_definition"),
    ([], None, "no_approved_definition"),
    ([{**r, "status": "approved"} for r in ROWS], None, "no_approved_definition"),  # two approved: name one
])
def test_never_a_silent_switch(rows, requested, code):
    with pytest.raises(definitions.DefinitionError) as e:
        definitions.choose(rows, "2026-06-03T00:00:00Z", requested)
    assert e.value.code == code


# ---------- the external metric (Ossie -> dbt MetricFlow) ----------
@pytest.mark.parametrize("ver", ["1", "2"])
def test_semantic_models_convert_through_metricflow_without_loss(ver):
    pytest.importorskip("ossie_dbt", reason="needs the ossie extra")
    from adapters.T82_ossie import metric

    manifest, issues = metric.convert(VS[ver])
    assert issues == []  # a converter issue would be a lossy conversion, reported as an exclusion
    sql = metric.metric_sql(manifest)
    assert f"g_semantic.issuer_group_v{ver}" in sql[metric.GROUP_METRIC]
    assert "LEFT OUTER JOIN" in sql[metric.GROUP_METRIC] and "GROUP BY" in sql[metric.GROUP_METRIC]
    assert "issuer_group" not in sql[metric.TOTAL_METRIC]


def test_basis_points_round_half_up():
    from adapters.T82_ossie.metric import bps

    assert (bps(2000000, 10000000), bps(1, 20000), bps(1, 20001), bps(0, 0)) == (2000, 1, 0, 0)


# ---------- the manual-change baseline ----------
def test_manual_copies_implement_v1_and_each_edit_finds_exactly_one_place():
    from jobs.g_definition import baseline

    texts = {k: (baseline.MANUAL / c["file"]).read_text() for k, c in baseline.COPIES.items()}
    for key, old, new in baseline.EDITS:
        assert texts[key].count(old) == 1, (key, old)
        texts[key] = texts[key].replace(old, new)
    assert "verifiedControl" not in texts["cypher"] and "verified_control" not in texts["sql"] + texts["bi"]
    assert len({k for k, _, _ in baseline.EDITS}) == len(baseline.COPIES) == 3
