"""Architecture C against the live stack (local holdings path): one verified group per position beside direct issuer
aggregation and the one-level hierarchy join, the B correction moving the verified view, and the adverse cases
(duplicate path, conflict, missing issuer, cycle, stale snapshot). The Spark path is tested in test_lake.py."""

import json
from pathlib import Path

import pytest

from adapters.T07_postgresql import sync
from graph.reset import reset
from services.exposure.exposure import ExposureError, exposure
from tests.golden.conftest import ANSWERS, RUN, reseed

pytestmark = pytest.mark.neo4j
C = ANSWERS["C"]
JUNE1, JUNE3 = "2026-06-01T12:00:00Z", "2026-06-03T00:00:00Z"
ADVERSE = "ctest"
FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "seed/fixtures/c-adverse/fixture.json").read_text())
EXPECT = FIXTURE["expected"]


def by(rows, key):
    return {r[key]: r for r in rows}


def test_june1_matches_answer_key(session):
    want = C["asOf_2026-06-01"]
    e = exposure(session, "N", C["portfolio"], JUNE1, parents=sync.hierarchy_parents("N", JUNE1))
    assert e["snapshot"]["snapshotId"] == C["snapshot"] and e["stale"] is False
    assert (e["totalMinor"], e["currency"], e["limitBps"]) == (C["totalMinor"], C["currency"], C["limitBps"])
    assert by(e["direct"], "issuerId")["AT"] == {"issuerId": "AT", "valueMinor": want["directAtlasMinor"],
                                                       "bps": want["directAtlasBps"], "breached": False}
    at = by(e["groups"], "groupId")["AT"]
    assert (at["valueMinor"], at["bps"]) == (want["groupAtlasMinor"], want["groupAtlasBps"])
    assert at["members"] == want["groupIssuers"]
    assert at["breached"] is want["limitBreached"] and "AT" in e["breaches"]
    assert e["disputed"] == [] and e["unknown"]["valueMinor"] == 0
    assert e["reconciliation"] == {"positions": 3, "positionsMinor": C["totalMinor"], "assignedMinor": C["totalMinor"],
                                   "unknownMinor": 0, "balanced": True}
    assert e["evidenceIds"] == ["doc:F1", "doc:F2"]
    s2 = by(e["positions"], "positionId")["H1:FUND1:S2"]
    assert s2["groupPaths"] == [["CO", "BR", "AT"]] and s2["groupHopIds"] == [["BR-CO", "AT-BR"]]


def test_baselines_miss_the_hidden_position(session):
    """Direct issuer aggregation and the customer's one-level hierarchy join both leave Atlas at 20%: CO's parent is
    BR, and the join stops there. Only the verified graph assignment reaches Atlas's 50%."""
    e = exposure(session, "N", "FUND1", JUNE1, parents=sync.hierarchy_parents("N", JUNE1))
    hj = by(e["hierarchyJoin"], "groupId")
    assert (hj["AT"]["valueMinor"], hj["AT"]["breached"]) == (2000000, False)
    assert hj["BR"]["valueMinor"] == 3000000
    assert by(e["direct"], "issuerId")["AT"]["breached"] is False
    assert by(e["groups"], "groupId")["AT"]["breached"] is True


def test_correction_moves_the_verified_view_and_flags_the_dispute(db, session):
    want = C["asOf_2026-06-03_withCorrection"]
    try:
        sync.correct(RUN, "b-correction")
        assert sync.apply(RUN)["accepted"] == 1
        e = exposure(session, "N", "FUND1", JUNE3)
        groups = by(e["groups"], "groupId")
        assert (groups["AT"]["valueMinor"], groups["AT"]["bps"]) == (want["verifiedGroupAtlasMinor"],
                                                                     want["verifiedGroupAtlasBps"])
        assert groups["CO"]["valueMinor"] == 3000000  # CO is its own verified group now
        assert ("AT" in e["breaches"]) is want["limitBreachedOnVerified"]
        assert e["disputed"] == [{"groupId": "AT", "valueMinor": want["disputedMinor"], "bps": want["disputedBps"],
                                  "breached": False, "positionIds": ["H1:FUND1:S2"], "hopIds": ["BR-CO"]}]
        assert e["totalMinor"] == C["totalMinor"]  # H1 is fixed: only the ownership view moved
        # what was known on June 1 is unchanged
        june1 = exposure(session, "N", "FUND1", JUNE1)
        assert by(june1["groups"], "groupId")["AT"]["valueMinor"] == C["asOf_2026-06-01"]["groupAtlasMinor"]
        assert june1["disputed"] == []
    finally:
        reseed()


@pytest.fixture(scope="module")
def adverse(db):
    rep = reseed(ADVERSE, fixtures=("c-adverse",))
    yield rep
    reset(ADVERSE)
    sync.reset(ADVERSE)


def test_adverse_statuses_and_unknown_weight(adverse, session):
    want = EXPECT["asOf_2026-06-01_HT1"]
    e = exposure(session, "T", "FUNDT", "2026-06-01T00:00:00Z")
    assert e["snapshot"]["snapshotId"] == "HT1" and e["stale"] is False
    assert {p["positionId"]: p["status"] for p in e["positions"]} == want["statuses"]
    assert e["totalMinor"] == want["totalMinor"]  # unresolved value stays in the denominator
    assert (e["unknown"]["valueMinor"], e["unknown"]["bps"]) == (want["unknownMinor"], want["unknownBps"])
    g = by(e["groups"], "groupId")
    assert set(g) == set(want["groups"])
    assert (g["GP"]["valueMinor"], g["GP"]["bps"], g["GP"]["positionIds"]) == (
        want["groups"]["GP"]["valueMinor"], want["groups"]["GP"]["bps"], want["groups"]["GP"]["positions"])
    assert e["reconciliation"]["balanced"] is True


def test_duplicate_path_counts_the_position_once(adverse, session):
    e = exposure(session, "T", "FUNDT", "2026-06-01T00:00:00Z")
    ts1 = by(e["positions"], "positionId")["HT1:FUNDT:TS1"]
    assert ts1["groupPaths"] == EXPECT["asOf_2026-06-01_HT1"]["TS1paths"]
    assert by(e["groups"], "groupId")["GP"]["valueMinor"] == 1000000 + 2000000  # TS1 once, not twice


def test_conflicting_groups_go_to_review(adverse, session):
    e = exposure(session, "T", "FUNDT", "2026-06-01T00:00:00Z")
    assert [r["positionId"] for r in e["review"]] == EXPECT["asOf_2026-06-01_HT1"]["review"]
    assert e["review"][0]["candidateGroupIds"] == ["GP", "GQ"]
    assert by(e["positions"], "positionId")["HT1:FUNDT:TS3"]["groupId"] is None


def test_stale_snapshot_and_publication_date(adverse, session):
    want = EXPECT["asOf_2026-06-03"]
    latest = exposure(session, "T", "FUNDT", JUNE3)
    assert latest["snapshot"]["snapshotId"] == want["defaultSnapshot"] and latest["stale"] is False
    assert latest["totalMinor"] == want["totalMinor"]
    pinned = exposure(session, "T", "FUNDT", JUNE3, snapshot_id="HT1")
    assert pinned["stale"] is want["pinnedHT1Stale"] and pinned["snapshot"]["latestSnapshotId"] == "HT2"
    # HT2 is invisible to a June 1 question: publication date, not portfolio date, decides what was known
    with pytest.raises(ExposureError) as err:
        exposure(session, "T", "FUNDT", "2026-06-01T00:00:00Z", snapshot_id="HT2")
    assert err.value.code == "no_snapshot"
    with pytest.raises(ExposureError) as err:
        exposure(session, "T", "FUNDT", "2026-05-30T00:00:00Z")
    assert err.value.code == "no_snapshot"


def test_tenants_never_join(adverse, session):
    with pytest.raises(ExposureError):
        exposure(session, "N", "FUNDT", JUNE1)
    with pytest.raises(ExposureError):
        exposure(session, "T", "FUND1", JUNE1)
