"""The end-to-end verification against the live stack (make up): every walkthrough step in its state, failure
injection (pause ingestion, remove a filing), recovery (resume, reset) and every architecture's baseline. The recorded
run is left out here (make rehearse writes one). The verification ends with a reset, so the run is back to its seeded
state afterwards."""

import os

import pytest

from services.presenter import controls, rehearse
from tests.golden.conftest import RUN

pytestmark = pytest.mark.neo4j
BASE = os.environ.get("CF_GATEWAY_URL", "http://127.0.0.1:8090")


@pytest.fixture(scope="module")
def report(db):
    try:
        return rehearse.Rehearsal(RUN, BASE, say=lambda *_: None).run_all(do_record=False)
    except SystemExit as e:  # a required backend is down: the preflight names it
        pytest.skip(str(e))


def test_the_rehearsal_passes(report):
    assert report["ok"], report["failures"]


def test_every_runbook_step_ran(report):
    assert [s["at"] for s in report["steps"]] == [s["at"] for s in rehearse.scenes.runbook()]
    for s in report["steps"]:
        assert s.get("skipped") or all(c["status"] == 200 for c in s["checks"]), s


def test_paused_ingestion_is_shown_as_stale_and_recovers(report):
    paused = next(s for s in report["steps"] if s["state"] == "paused")
    assert paused["checks"][0]["stale"] is True
    resumed = report["recovery"][0]
    assert resumed["action"] == "resume ingestion" and resumed["checks"][0]["stale"] is False


def test_every_scene_has_a_baseline(report):
    keys = [b["baseline"] for b in report["baselines"]]
    assert {k[0] for k in keys} == set("ABCDEFG")
    assert sum(k.startswith(("B@", "C@")) for k in keys) == 4


def test_reset_is_repeatable(report):
    assert controls.status(RUN)["state"] == "original"
    ms = [controls.reset(RUN)["ms"] for _ in range(2)]
    assert controls.status(RUN)["state"] == "original"
    assert all(m < 60_000 for m in ms), ms
