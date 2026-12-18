"""Architecture A through the flagship path: Kafka KRaft, Kafka Connect and the Neo4j sink connector running the same
generated statements as the local replay. Skipped unless `make up PROFILE=flagship` is running and the kafka extra is
installed (uv run --extra kafka pytest)."""

import json
import time

import pytest

from graph.reset import reset
from graph.tools import run_tool
from seed.pipeline import seed_run
from tests.golden.conftest import RUN, reseed, stable

kafka = pytest.importorskip("adapters.T05_kafka.kafka", reason="needs the kafka extra: uv run --extra kafka pytest")
pytestmark = [pytest.mark.neo4j, pytest.mark.kafka]
RUN_K = "ktest"
BASE = {"tenant": "L", "source": "ledger", "version": 1, "effectiveTo": None, "run": RUN_K,
        "observedAt": "2026-06-01T00:00:00Z", "effectiveFrom": "2026-06-01T00:00:00Z"}


@pytest.fixture(scope="module")
def flagship(db):
    try:
        st = kafka.status()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"Kafka Connect not reachable ({e}); run `make up PROFILE=flagship`")
    if st["connector"] != "RUNNING" or "FAILED" in st["tasks"]:
        kafka.setup()
    reset(RUN_K)
    yield db
    reset(RUN_K)
    reseed()  # leave demo42 as the local path built it


def snapshot(db, run=RUN) -> tuple[list, list]:
    drv, name = db[0], db[1]
    nodes = drv.execute_query(
        "MATCH (n {run: $run}) WHERE NOT n:SinkIssue AND NOT n:SourceWatermark "
        "RETURN labels(n) AS l, properties(n) AS p", run=run, database_=name).records
    rels = drv.execute_query(
        "MATCH (a {run: $run})-[r]->(b) WHERE NOT a:SinkIssue "
        "RETURN labels(a)[0] + ':' + a.id AS a, type(r) AS t, labels(b)[0] + ':' + b.id AS b, properties(r) AS p",
        run=run, database_=name).records

    def norm(x):
        return json.dumps(x, sort_keys=True, default=str)
    return (sorted(norm([sorted(r["l"]), stable(r["p"])]) for r in nodes),
            sorted(norm([r["a"], r["t"], r["b"], stable(r["p"])]) for r in rels))


def issues(session, status):
    return [i for i in run_tool(session, "sink_issues", status=status, limit=500) if i["run"] == RUN_K]


def wait(pred, timeout=30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(0.25)
    return False


def test_kafka_path_builds_the_same_graph_as_local(flagship):
    local = snapshot(flagship)
    reset(RUN)
    from adapters.T07_postgresql import sync
    sync.reset(RUN)
    rep = seed_run(RUN, quiet=True, stream="kafka")
    assert rep["replay"]["sinkIssues"]["quarantined"] == 0
    assert rep["replay"]["alerts"]["opened"] == 1
    assert snapshot(flagship) == local


def test_redelivery_and_connector_restart_give_one_transfer_one_candidate(flagship, session):
    events = kafka.run_events(RUN)
    kafka.publish(events)
    kafka.restart_tasks()
    assert wait(lambda: kafka.status()["tasks"] == ["RUNNING"])
    kafka.publish(events)
    assert kafka.wait_for_sink() == 0
    stats = kafka.alerts(run=RUN)
    assert stats["opened"] == 0 and stats["alreadyOpen"] >= 1
    n = session.run("MATCH (p:Payment {tenant: 'N', id: 'P7'}) RETURN count(p) AS c").single()["c"]
    assert n == 1
    assert len(run_tool(session, "alert_candidates", tenant="N", paymentId="P7")) == 1


def test_malformed_event_is_parked_and_the_task_keeps_running(flagship, session):
    bad = {"table": "payments", **BASE, "sourceId": "KBAD", "id": "KBAD", "eventId": "KEBAD",
           "type": "payment.posted", "amountMinor": "lots", "currency": "USD", "payerId": "KA1", "payeeId": "KA2",
           "prevVersion": None}
    kafka.publish([bad])
    assert kafka.wait_for_sink() == 0
    assert wait(lambda: any(i["table"] == "payments" and "KBAD" in i["issueId"] for i in issues(session, "quarantined")))
    i = next(i for i in issues(session, "quarantined") if "KBAD" in i["issueId"])
    assert i["code"] == "CF_INVALID" and any("amountMinor" in p for p in i["problems"])
    assert json.loads(i["payload"])["amountMinor"] == "lots"
    assert kafka.status() | {"trace": []} == {"connector": "RUNNING", "tasks": ["RUNNING"], "trace": []}
    assert session.run("MATCH (p:Payment {tenant: 'L', id: 'KBAD'}) RETURN count(p) AS c").single()["c"] == 0


def test_missing_endpoint_is_retried_until_it_lands(flagship, session):
    pay = {"table": "payments", **BASE, "sourceId": "KP1", "id": "KP1", "eventId": "KE1", "type": "payment.posted",
           "amountMinor": 500, "currency": "USD", "payerId": "KA1", "payeeId": "KA2", "prevVersion": None}
    kafka.publish([pay])  # arrives before its accounts (another topic)
    assert kafka.wait_for_sink() == 0
    assert wait(lambda: any("KP1" in i["issueId"] for i in issues(session, "retry")))
    kafka.publish([{"table": "accounts", **BASE, "sourceId": a, "id": a} for a in ("KA1", "KA2")])
    assert kafka.wait_for_sink() == 0
    rep = kafka.drain(run=RUN_K)
    assert rep["republished"] >= 1
    assert any("KP1" in i["issueId"] for i in issues(session, "resolved"))
    assert not any("KP1" in i["issueId"] for i in issues(session, "retry"))
    row = session.run("MATCH (:Account {tenant: 'L', id: 'KA1'})-[:SENT]->(p:Payment {tenant: 'L', id: 'KP1'}) "
                      "RETURN count(p) AS c").single()
    assert row["c"] == 1
