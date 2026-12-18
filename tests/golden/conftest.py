"""Shared fixtures for golden tests against the local stack (make up: Neo4j and PostgreSQL)."""

import json
from pathlib import Path

import pytest

from adapters.T07_postgresql import sync
from graph.connection import driver
from graph.reset import reset
from seed.pipeline import seed_run

RUN = "demo42"
# Properties that differ between two seeds of the same run by design: each seed creates a fresh OpenFGA store (and
# writes the model into it), and the valuation job records when it ran.
PER_SEED = frozenset({"storeId", "modelId", "computedAt"})
ANSWERS = json.loads((Path(__file__).resolve().parents[2] / "seed/answers/tiny.json").read_text())


def reseed(run: str = RUN, fixtures=None) -> dict:
    """Hermetic state: delete the run from Neo4j and PostgreSQL, then run the full seed pipeline."""
    reset(run)
    sync.reset(run)
    return seed_run(run, quiet=True, **({"fixtures": fixtures} if fixtures else {}))


@pytest.fixture(scope="session")
def db():
    try:
        drv, name = driver()
        drv.verify_connectivity()
        with sync.connect() as c:
            c.execute("SELECT 1")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"local stack not reachable ({e}); run `make up`")
    report = reseed()
    yield drv, name, report
    drv.close()


@pytest.fixture
def session(db):
    drv, name, _ = db
    with drv.session(database=name) as s:
        yield s


def q(db, cypher, **params):
    drv, name = db[0], db[1]
    return [r.data() for r in drv.execute_query(cypher, params, database_=name).records]


def stable(props: dict) -> dict:
    """Properties without the per-seed ones, for comparing graphs built by two seeds."""
    return {k: v for k, v in props.items() if k not in PER_SEED}
