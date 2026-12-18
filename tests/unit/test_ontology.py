import copy

import pytest

from graph.ontology import Ontology, OntologyError, cypher_labels_and_types


@pytest.fixture(scope="module")
def onto():
    return Ontology.load().validate()


def broken(onto, mutate):
    doc = copy.deepcopy(onto.doc)
    mutate(doc)
    return Ontology(doc)


def test_document_is_valid(onto):
    assert onto.doc["schema"].endswith("/3.0.0/schema.json")
    assert not onto.problems


def test_every_node_has_a_key_and_run_index(onto):
    for nid, n in onto.nodes.items():
        key = onto.key(nid)
        assert key[0] == "tenant", nid
        assert any(i["properties"] == ["run"] for i in n["extensions"]["indexes"].values()), nid


def test_ddl_is_deterministic_and_complete(onto):
    a = [s.cypher for s in onto.statements()]
    b = [s.cypher for s in Ontology.load().validate().statements()]
    assert a == b
    assert any("IS NODE KEY" in c and "(n:Party)" in c for c in a)
    assert any("IS RELATIONSHIP KEY" in c and "[r:USED]" in c for c in a)


def test_schema_violation_is_reported(onto):
    o = broken(onto, lambda d: d["nodes"]["party"].__setitem__("colour", "red"))
    with pytest.raises(OntologyError, match="schema"):
        o.validate()


def test_dangling_relationship_end_is_reported(onto):
    o = broken(onto, lambda d: d["relationships"]["holds"]["to"].__setitem__("node", "nope"))
    with pytest.raises(OntologyError, match="not defined"):
        o.validate()


def test_tool_with_unknown_label_fails(onto):
    def m(d):
        d["extensions"]["tools"]["bad"] = {"type": "CANONICAL_READ_QUERY", "name": "x", "description": "x",
                                           "query": "MATCH (a:Ghost)-[:HAUNTS]->(b:Party) RETURN a"}
    with pytest.raises(OntologyError) as e:
        broken(onto, m).validate()
    assert "Ghost" in str(e.value) and "HAUNTS" in str(e.value)


def test_read_tool_with_write_clause_fails(onto):
    def m(d):
        d["extensions"]["tools"]["bad"] = {"type": "CANONICAL_READ_QUERY", "name": "x", "description": "x",
                                           "query": "MATCH (p:Party) DETACH DELETE p"}
    with pytest.raises(OntologyError, match="write clause"):
        broken(onto, m).validate()


def test_undeclared_tool_parameter_fails(onto):
    def m(d):
        d["extensions"]["tools"]["party_by_id"]["parameters"].pop("partyId")
    with pytest.raises(OntologyError, match="not declared"):
        broken(onto, m).validate()


def test_mapping_column_must_exist(onto):
    def m(d):
        d["extensions"]["data_source_mappings"]["seed"][0]["properties"]["name"] = {"column": "nope"}
    with pytest.raises(OntologyError, match="column nope"):
        broken(onto, m).validate()


def test_unpinned_schema_version_fails(onto):
    o = broken(onto, lambda d: d.__setitem__("schema", "https://neo4j.com/docs/ontology-graph-spec/9.9.9/schema.json"))
    with pytest.raises(OntologyError, match="pinned"):
        o.validate()


def test_label_extraction_ignores_strings():
    labels, types = cypher_labels_and_types("MATCH (a:Party {name: '(x:Fake)'})-[:OWNS|HOLDS]->(b) RETURN a")
    assert labels == {"Party"} and types == {"OWNS", "HOLDS"}
