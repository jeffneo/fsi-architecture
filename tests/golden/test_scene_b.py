"""Architecture B against the live stack: PostgreSQL system of record -> sink -> Neo4j, graph result beside the recursive SQL
baseline, the correction through the outbox, and the adverse cases (cycle, truncation, duplicate name, deleted link)."""

import json

import pytest

from adapters.T07_postgresql import sync
from graph.ontology import Ontology
from graph.reset import reset
from graph.sink import apply_events, event_from_row
from graph.tools import run_tool
from services import definitions
from services.ownership.control import control
from tests.golden.conftest import ANSWERS, RUN, reseed

pytestmark = pytest.mark.neo4j
B = ANSWERS["B"]
JUNE1, JUNE3 = "2026-06-01T12:00:00Z", "2026-06-03T00:00:00Z"
ADVERSE = "btest"


def graph_rows(session, tenant, party, as_of):
    d = definitions.resolve(session, tenant, as_of)
    return run_tool(session, "ownership_paths", tenant=tenant, partyId=party, asOf=as_of,
                    definitionId=d["definitionId"], limit=200)


def assert_same_as_sql(session, tenant, party, as_of):
    g = graph_rows(session, tenant, party, as_of)
    # the approved definition (cf-control@1) is verified control on every hop, the rule the SQL baseline encodes
    for r in g:
        assert r.pop("controlPrefix") == r["verifiedPrefix"]
        assert all(h.pop("controls") == h["verifiedControl"] for h in r["hops"])
    s = sync.baseline(tenant, party, as_of)
    key = lambda r: (len(r["chain"]), r["chain"])
    assert sorted(g, key=key) == sorted(s, key=key), f"graph and SQL differ for {tenant}/{party} at {as_of}"
    return g


def test_bootstrap_rows_hash_equal_the_generated_fixture(db):
    boot = db[2]["bootstrap"]
    assert boot["matchesFixture"] is True
    assert boot["rejected"] == 0 and boot["pendingRetry"] == 0
    assert boot["reviewCandidates"] == []


def test_june1_matches_answer_key(session):
    view = control(session, "N", "CO", JUNE1)
    assert view["indirectInterest"] == B["indirectInterest"]
    assert view["verifiedControlPaths"] == B["asOf_2026-06-01"]["verifiedControlPaths"]
    assert view["disputedLinks"] == B["asOf_2026-06-01"]["disputedLinks"]
    assert {"doc:F1", "doc:F2"} <= set(view["evidenceIds"])
    assert view["flags"] == {"circular": [], "truncated": []}


def test_graph_equals_recursive_sql_on_the_tiny_fixture(session):
    for as_of in (JUNE1, JUNE3, "2025-12-31T00:00:00Z"):
        assert_same_as_sql(session, "N", "CO", as_of)
    assert graph_rows(session, "N", "CO", "2025-12-31T00:00:00Z") == []  # nothing known before 2026


def test_correction_through_the_outbox(db, session):
    try:
        first = sync.correct(RUN, "b-correction")
        assert first["written"] == ["BR-CO v2"]
        assert sync.correct(RUN, "b-correction")["written"] == []  # the source refuses a second copy

        applied = sync.apply(RUN)
        assert (applied["read"], applied["accepted"], applied["pendingRetry"]) == (1, 1, 0)
        assert applied["watermark"] > applied["from"]

        june3 = control(session, "N", "CO", JUNE3)
        want = B["asOf_2026-06-03_withCorrection"]
        assert june3["verifiedControlPaths"] == want["verifiedControlPaths"]
        assert june3["disputedLinks"] == want["disputedLinks"]
        # economic interest is unchanged: a withdrawn control assertion is not zero risk
        assert june3["indirectInterest"] == B["indirectInterest"]
        assert "doc:F2" in june3["evidenceIds"]

        june1 = control(session, "N", "CO", JUNE1)  # knowledge as of June 1 did not include the correction
        assert june1["verifiedControlPaths"] == B["asOf_2026-06-01"]["verifiedControlPaths"]
        for as_of in (JUNE1, JUNE3):
            assert_same_as_sql(session, "N", "CO", as_of)

        again = sync.apply(RUN)  # nothing after the watermark
        assert again["read"] == 0 and again["watermark"] == applied["watermark"]

        # a redelivered outbox event is a duplicate, not a second version
        with sync.connect() as c:
            payload = c.execute("SELECT payload FROM outbox WHERE run = %s ORDER BY outbox_id DESC LIMIT 1",
                                (RUN,)).fetchone()[0]
        out = apply_events(session, [payload], sync._statements())
        assert (out.accepted, out.duplicate) == (0, 1)
        versions = session.run("MATCH (a:OwnershipAssertion {tenant: 'N', id: 'BR-CO'}) "
                               "RETURN collect(a.version) AS v").single()["v"]
        assert sorted(versions) == [1, 2]
    finally:
        reseed()


def test_snapshot_watermark_is_aligned_with_the_outbox(db, session):
    """A bootstrap taken after the correction already contains it, so the outbox poller must not apply it again."""
    try:
        sync.correct(RUN, "b-correction")
        boot = sync.bootstrap(RUN, verify_against_fixture=False)
        with sync.connect() as c:
            high = c.execute("SELECT max(outbox_id) FROM outbox").fetchone()[0]
        assert boot["watermark"] == high
        assert sync.apply(RUN)["read"] == 0
        assert control(session, "N", "CO", JUNE3)["disputedLinks"] == [["BR", "CO"]]
    finally:
        reseed()


# ---------- adverse cases, tenant T, run btest ----------
@pytest.fixture(scope="module")
def adverse(db):
    rep = reseed(ADVERSE, fixtures=("b-adverse",))
    yield rep
    reset(ADVERSE)
    sync.reset(ADVERSE)


def test_cycle_is_flagged_and_stops(adverse, session):
    rows = assert_same_as_sql(session, "T", "CC", JUNE1)
    view = control(session, "T", "CC", JUNE1)
    assert view["flags"]["circular"] == [["CC", "CA", "CB", "CC"]]
    assert view["indirectInterest"] == [{"path": ["CA", "CB", "CC"], "stakeBps": 2500}]
    assert max(len(r["hops"]) for r in rows) == 3


def test_six_hop_limit_flags_truncation(adverse, session):
    assert_same_as_sql(session, "T", "L8", JUNE1)
    view = control(session, "T", "L8", JUNE1)
    assert view["flags"]["truncated"] == [["L2", "L3", "L4", "L5", "L6", "L7", "L8"]]
    assert all(len(p["path"]) <= 7 for p in view["indirectInterest"])
    # 0.9^6 rounded half up per hop: 9000, 8100, 7290, 6561, 5905, 5315
    assert {"path": ["L2", "L3", "L4", "L5", "L6", "L7", "L8"], "stakeBps": 5315} in view["indirectInterest"]
    assert view["unverifiedLinks"] == [["L7", "L8"]] and view["disputedLinks"] == []
    # the hop into L8 is not verified: the verified chain stops at L7, as AT -> BR does after the B correction
    assert view["verifiedControlPaths"] == [["L2", "L3", "L4", "L5", "L6", "L7"]]


def test_duplicate_company_name_goes_to_review_not_merge(adverse, session):
    assert adverse["bootstrap"]["reviewCandidates"] == [
        {"tenant": "T", "nameKey": "coral components", "partyIds": ["DN1", "DN2"], "status": "open"}]
    n = session.run("MATCH (p:Party {tenant: 'T'}) WHERE p.id IN ['DN1', 'DN2'] RETURN count(p) AS c").single()["c"]
    assert n == 2


def test_deleted_link_through_the_outbox(adverse, session):
    before = "2026-02-01T00:00:00Z"
    assert control(session, "T", "DL2", before)["paths"][0]["chain"] == ["DL1", "DL2"]
    sync.correct(ADVERSE, "b-adverse")
    assert sync.apply(ADVERSE)["accepted"] == 1
    assert control(session, "T", "DL2", "2026-04-01T00:00:00Z")["paths"] == []
    # what was known on Feb 1 still shows the link; version 1 stays as evidence
    assert control(session, "T", "DL2", before)["paths"][0]["chain"] == ["DL1", "DL2"]
    for as_of in (before, "2026-04-01T00:00:00Z"):
        assert_same_as_sql(session, "T", "DL2", as_of)


def test_out_of_order_versions_wait_for_their_predecessor(adverse, session):
    """Version 2 delivered before version 1 is retried until version 1 lands; nothing is dropped or half-written."""
    onto = Ontology.load().validate()
    base = {"tenant": "T", "source": "registry", "observedAt": "2026-01-01T00:00:00Z",
            "effectiveFrom": "2026-01-01T00:00:00Z", "effectiveTo": "", "run": ADVERSE, "id": "CA-DN1",
            "sourceId": "CA-DN1", "ownerId": "CA", "ownedId": "DN1", "docId": "", "supersedesDocId": "",
            "chunkId": "", "verifiedControl": "true", "stakeBps": "1000"}
    v1 = event_from_row(onto, "ownership", base | {"version": "1", "prevVersion": ""})
    v2 = event_from_row(onto, "ownership", base | {"version": "2", "prevVersion": "1", "stakeBps": "1500",
                                                   "observedAt": "2026-02-01T00:00:00Z"})
    out = apply_events(session, [v2, v1], sync._statements())
    assert (out.accepted, out.retried, len(out.pending)) == (2, 1, 0)
    assert session.run("MATCH (:OwnershipAssertion {tenant: 'T', id: 'CA-DN1', version: 2})-[:SUPERSEDES]->"
                       "(:OwnershipAssertion {version: 1}) RETURN count(*) AS c").single()["c"] == 1


def test_padded_source_values_are_normalized():
    row = {"tenant": "N  ", "source": "registry", "party_id": "CO   ", "version": 1, "name": " Coral Components  ",
           "party_type": "Company", "observed_at": None, "effective_from": None, "effective_to": None, "run": "x"}
    out = sync.to_rows("parties", row)
    assert (out["tenant"], out["id"], out["name"]) == ("N", "CO", "Coral Components")
    assert json.dumps(sync.name_key("CORAL  COMPONENTS, Ltd.")) == json.dumps("coral components")
