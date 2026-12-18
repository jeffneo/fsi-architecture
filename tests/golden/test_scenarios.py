"""Further reference scenarios on Neo4j (README M8): each bundle loads into its own run and every registered comparator
answers its four cases as the answer key says, through canonical tools only. Adapter graph effects MERGE into the
adapter's run with exactly the counts they declare (applied twice, then deleted)."""

import pytest

from adapters.contract import harness as contracts
from jobs.scenarios import catalog, harness

pytestmark = pytest.mark.neo4j
BUILT = sorted({catalog.bundle_of(s) for s in harness.all_comparators(strict=False)} - {"core"})
EFFECTS = [t for t in contracts.all_contract_ids() if contracts.load_contract(t)[0].ontology]


@pytest.mark.parametrize("bundle", BUILT)
def test_bundle_comparators(db, bundle):
    results = harness.run_bundle(bundle, say=lambda *_: None)
    assert results, f"no comparators ran for {bundle}"
    assert [r["scenario"] for r in results if not r["ok"]] == [], {r["scenario"]: r["failures"] for r in results}


@pytest.mark.skipif("core" not in {catalog.bundle_of(s) for s in harness.all_comparators(strict=False)},
                    reason="no core scenario comparators yet")
def test_core_comparators(db):
    results = harness.run_bundle("core", say=lambda *_: None)
    assert [r["scenario"] for r in results if not r["ok"]] == [], {r["scenario"]: r["failures"] for r in results}


@pytest.mark.parametrize("tid", EFFECTS)
def test_adapter_effect_applies(db, tid):
    r = contracts.verify(tid, apply=True)
    assert r["ok"], r["failures"]
