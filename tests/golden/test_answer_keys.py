"""The hand-written answer keys must equal what the independent oracle computes from the fixtures."""

import json
from pathlib import Path

import pytest

from tests.golden import oracle

KEYS = json.loads((Path(__file__).resolve().parents[2] / "seed/answers/tiny.json").read_text())
CUT = KEYS["cutoff"]
JUNE3 = "2026-06-03T00:00:00Z"


def test_a_connected_payment():
    a = KEYS["A"]
    got = oracle.device_paths(a["payer"], CUT)
    assert got["directPriorCases"] == a["directPriorCases"]
    assert got["devicePaths"] == a["devicePaths"]
    assert got["sharedDevices"] == a["excluded"]["sharedDevices"]
    assert got["futureCases"] == a["excluded"]["futureCases"]
    assert len({p["linkedAccount"] for p in got["devicePaths"]}) == a["alertCandidates"]


def test_a_future_case_becomes_visible_only_later():
    later = oracle.device_paths("A1", "2026-06-11T00:00:00Z")
    assert later["directPriorCases"] == ["K2"]


def test_b_ownership():
    b = KEYS["B"]
    assert oracle.indirect_interest("AT", CUT) == b["indirectInterest"]
    assert oracle.control_view("AT", CUT, with_correction=True) == b["asOf_2026-06-01"], "correction is invisible on June 1"
    assert oracle.control_view("AT", JUNE3, with_correction=True) == b["asOf_2026-06-03_withCorrection"]


def test_c_exposure():
    c = KEYS["C"]
    j1 = oracle.exposure("AT", CUT, with_correction=True)
    assert j1["totalMinor"] == c["totalMinor"]
    exp = c["asOf_2026-06-01"]
    assert (j1["directMinor"], j1["directBps"]) == (exp["directAtlasMinor"], exp["directAtlasBps"])
    assert (j1["groupIssuers"], j1["groupMinor"], j1["groupBps"]) == (
        exp["groupIssuers"], exp["groupAtlasMinor"], exp["groupAtlasBps"])
    assert (j1["groupBps"] > c["limitBps"]) == exp["limitBreached"]
    j3 = oracle.exposure("AT", JUNE3, with_correction=True)
    exp3 = c["asOf_2026-06-03_withCorrection"]
    assert (j3["groupMinor"], j3["groupBps"]) == (exp3["verifiedGroupAtlasMinor"], exp3["verifiedGroupAtlasBps"])
    assert (j3["disputedMinor"], j3["disputedBps"]) == (exp3["disputedMinor"], exp3["disputedBps"])
    assert (j3["groupBps"] > c["limitBps"]) == exp3["limitBreachedOnVerified"]


def test_d_tiny_proof():
    d = KEYS["D"]["tinyProof"]
    got = oracle.device_paths("A1", CUT)
    assert got["uniquePriorConfirmedNeighbors"] == d["uniquePriorConfirmedNeighbors"]
    assert len(got["directPriorCases"]) == d["directCases"]


def test_e_expected_evidence():
    e = KEYS["E"]["expect"]
    x = oracle.exposure("AT", KEYS["E"]["asOf"], with_correction=True)
    assert x["directBps"] == e["directBps"]
    assert x["groupBps"] - x["directBps"] == e["controlledBps"]
    assert x["groupRows"] == e["holdingRows"]
    assert oracle.citations("AT", KEYS["E"]["asOf"]) == e["citations"]


def test_f_pricing_incident():
    f = KEYS["F"]
    got = oracle.pricing_incident()
    for k in ("overstatementMinor", "byPortfolioMinor", "byClientAccountMinor", "lineage", "reports", "owners",
              "advisersCurrent", "advisersExposureWindowOnly", "advisersNever"):
        assert got[k] == f[k], k


@pytest.mark.parametrize("cutoff,key", [(JUNE3, "asOf_2026-06-03_withCorrection"), (CUT, "asOf_2026-06-01")])
def test_g_definition_change(cutoff, key):
    g = KEYS["G"][key]
    v1 = oracle.exposure("AT", cutoff, with_correction=True, version="1")
    v2 = oracle.exposure("AT", cutoff, with_correction=True, version="2")
    assert v1["groupBps"] == g["v1GroupAtlasBps"]
    assert v2["groupBps"] == g["v2GroupAtlasBps"]
    if "v1DisputedBps" in g:
        assert v1["disputedBps"] == g["v1DisputedBps"]

