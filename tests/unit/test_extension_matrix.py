"""Phase 8 pieces that need no services: every adapter contract passes on its fixtures (normalized records valid,
graph effect valid in its ontology, answers equal the keys); every bundle composes with the core; the scenario catalog
agrees with the README and every built scenario has a comparator and a complete answer key."""

import pytest

from adapters.contract import harness
from graph import bundles
from jobs.scenarios import catalog

CONTRACTS = harness.all_contract_ids()


@pytest.mark.parametrize("tid", CONTRACTS)
def test_adapter_contract(tid):
    r = harness.verify(tid)
    assert r["ok"], r["failures"]


def test_every_contract_states_a_live_check_or_a_blocker():
    for tid in CONTRACTS:
        c, _ = harness.load_contract(tid)
        assert c.live or c.live_blocker, tid


def test_bundles_compose_with_the_core():
    assert bundles.check() == []


def test_scenario_catalog():
    assert catalog.check() == []


def test_every_scenario_has_an_owner_and_a_bundle():
    for s in catalog.load()["scenarios"]:
        assert s["owner"] and s["bundle"] in catalog.BUNDLES and s["id"] in catalog.BUNDLES[s["bundle"]], s["id"]
