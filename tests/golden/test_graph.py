"""Golden checks against the real local stack (make up: Neo4j and PostgreSQL). Seeds run demo42 through the full
pipeline (seed/pipeline.py): file loader, T07 PostgreSQL bootstrap and T05 event replay."""

import os
from collections import Counter

import pytest

from graph import load as loader
from graph.ontology import Ontology
from graph.reset import reset
from seed import generate
from tests.golden.conftest import reseed

pytestmark = pytest.mark.neo4j
RUN = "demo42"


@pytest.fixture(scope="module")
def onto():
    return Ontology.load().validate()


def q(db, cypher, **params):
    drv, name = db[0], db[1]
    return [r.data() for r in drv.execute_query(cypher, params, database_=name).records]


def test_server_is_pinned_enterprise_with_licensed_gds(db):
    comp = q(db, "CALL dbms.components() YIELD name, versions, edition RETURN versions[0] AS v, edition")[0]
    assert comp == {"v": "2026.11.0", "edition": "enterprise"}
    if os.environ.get("CF_SKIP_GDS"):
        pytest.skip("GDS not licensed in this environment (CI)")
    assert q(db, "RETURN gds.isLicensed() AS ok")[0]["ok"] is True


def test_every_generated_constraint_exists(db, onto):
    names = {r["name"] for r in q(db, "SHOW CONSTRAINTS YIELD name RETURN name")}
    names |= {r["name"] for r in q(db, "SHOW INDEXES YIELD name RETURN name")}
    missing = [s.name for s in onto.statements() if s.name not in names]
    assert not missing


# Nodes no mapping writes: one alert candidate (P7, architecture A), one PostgreSQL feed watermark (architecture B) and the four
# valuation deltas of the PX7 correction (architecture F: FUND1, FUND2, CA1, CA2), each correcting the bad price and landing in
# its portfolio or client account.
WRITTEN_BY_TOOLS = {"AlertCandidate": 1, "SourceWatermark": 1, "ValuationDelta": 4}
RELS_BY_TOOLS = {"ABOUT": 1, "CITES": 1, "CORRECTS": 4, "LANDS_IN": 4}


def test_node_counts_equal_generated_rows(db, onto):
    man = generate.generate(RUN, write=False)
    expected = Counter(WRITTEN_BY_TOOLS)
    for m in onto.mappings():
        if m["type"] == "NODE":
            expected[onto.label(m["node"])] += man["rows"][f"{m['table']}.csv"]
    got = {r["label"]: r["c"] for r in q(db, "MATCH (n) WHERE n.run = $run RETURN labels(n)[0] AS label, count(*) AS c",
                                          run=RUN)}
    assert got == dict(expected)


def test_relationship_counts_equal_applicable_rows(db, onto):
    """Every generated row whose endpoint columns are filled becomes exactly one relationship, whichever path wrote it."""
    _, tables = loader.read_run(RUN)
    by_type = Counter(RELS_BY_TOOLS)
    for m in onto.mappings():
        if m["type"] != "RELATIONSHIP":
            continue
        cols = [x["relationship_column"] for x in m["from_node_identifier"] + m["to_node_identifier"]]
        n = sum(all(r[c] for c in cols) for r in tables.get(m["table"], []))
        if n:
            by_type[onto.relationships[m["relationship"]]["type"]] += n
    got = {r["t"]: r["c"] for r in q(db, "MATCH ()-[r]->() WHERE r.run = $run RETURN type(r) AS t, count(*) AS c",
                                     run=RUN)}
    assert got == dict(by_type)


def test_no_relationship_crosses_tenants(db):
    assert q(db, "MATCH (a)-[r]->(b) WHERE a.tenant <> b.tenant OR r.tenant <> a.tenant RETURN count(r) AS c")[0]["c"] == 0


def test_tenant_x_d9_is_not_tenant_n_d9(db):
    # collect() keeps match order, which Cypher does not define (it follows store layout after a reseed): sort it
    rows = q(db, "MATCH (d:Device {id: 'D9', run: $run})<-[:USED]-(a:Account) "
                 "RETURN d.tenant AS t, collect(a.id) AS accts ORDER BY t", run=RUN)
    assert [(r["t"], sorted(r["accts"])) for r in rows] == [("N", ["A1", "A2"]), ("X", ["XA1"])]


def test_every_record_carries_the_envelope(db):
    for kind, pat in (("node", "MATCH (x) WHERE x.run = $run"), ("rel", "MATCH ()-[x]->() WHERE x.run = $run")):
        bad = q(db, pat + " AND any(k IN ['tenant','source','sourceId','version','observedAt','effectiveFrom','run'] "
                      "WHERE x[k] IS NULL) RETURN count(x) AS c", run=RUN)[0]["c"]
        assert bad == 0, kind


def test_corrections_append_versions(db):
    rows = q(db, "MATCH (v2:Price {sourceId: 'PX7', version: 2})-[:SUPERSEDES]->(v1:Price {version: 1}) "
                 "RETURN v1.priceMinor AS bad, v2.priceMinor AS good")
    assert rows == [{"bad": 1250000, "good": 1000000}]


def test_canonical_tools_run(db, onto):
    tools = onto.all_tools()
    inv = q(db, tools["graph_inventory"]["query"], tenant="X", run=RUN)
    # tenant X: its own decoys, plus the business definitions every tenant in a run gets (architecture G)
    assert inv == [{"label": "Account", "nodes": 1}, {"label": "Chunk", "nodes": 1}, {"label": "Device", "nodes": 1},
                   {"label": "Document", "nodes": 1}, {"label": "OntologyVersion", "nodes": 2}]
    party = q(db, tools["party_by_id"]["query"], tenant="N", partyId="AT")
    assert party == [{"partyId": "AT", "name": "Atlas Holdings", "partyType": "Company"}]
    assert q(db, tools["party_by_id"]["query"], tenant="X", partyId="AT") == []


def test_loader_refuses_another_run_on_the_same_keys(db):
    generate.generate("clash-run")
    with pytest.raises(loader.LoadError, match="other runs"):
        loader.load("clash-run")
    assert q(db, "MATCH (n) WHERE n.run = 'clash-run' RETURN count(n) AS c")[0]["c"] == 0


def test_reset_deletes_exactly_one_run(db):
    q(db, "CREATE (:Party {tenant: 'Q', id: 'ISO', run: 'iso-other', source: 't', sourceId: 'ISO', version: 1, "
          "observedAt: datetime('2026-01-01T00:00:00Z'), effectiveFrom: datetime('2026-01-01T00:00:00Z'), "
          "name: 'Isolation sentinel', partyType: 'Company'})")
    databases = "SHOW DATABASES YIELD name RETURN collect(name) AS names"
    before = sorted(q(db, databases)[0]["names"])  # tools-storage exists only where Studio runs (not in CI)
    try:
        res = reset(RUN)
        assert res["remaining"] == 0 and res["deleted"] > 0
        assert q(db, "MATCH (n) WHERE n.run = 'iso-other' RETURN count(n) AS c")[0]["c"] == 1
        assert sorted(q(db, databases)[0]["names"]) == before
    finally:
        reset("iso-other")
        reseed()  # leave the default run loaded for the next test
    assert q(db, "MATCH (n) WHERE n.run = $run RETURN count(n) AS c", run=RUN)[0]["c"] > 0
