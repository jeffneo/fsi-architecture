"""Architecture A against the live stack: events through the shared sink, the direct-lookup baseline beside the two-hop device
expansion, idempotent replay, reversal, quarantine and retry of missing endpoints."""

import pytest

from adapters.T05_kafka import replay
from graph.connection import driver
from graph.reset import reset
from graph.sink import apply_events
from graph.tools import run_tool
from services.alerts.evaluate import MAX_DEVICE_DEGREE, assess
from tests.golden.conftest import ANSWERS, RUN, reseed

pytestmark = pytest.mark.neo4j
A = ANSWERS["A"]
CUTOFF = ANSWERS["cutoff"]


def p7(**over):
    ev = {"table": "payments", "tenant": "N", "source": "ledger", "sourceId": "P7", "version": 1,
          "observedAt": "2026-06-01T11:59:02Z", "effectiveFrom": "2026-06-01T11:59:00Z", "effectiveTo": None,
          "run": RUN, "id": "P7", "eventId": "E7", "type": "payment.posted", "amountMinor": 125000,
          "currency": "USD", "payerId": "A1", "payeeId": "A9", "prevVersion": None}
    return ev | over


def test_graph_finds_the_device_path_the_baseline_misses(session):
    a = assess(session, "N", "P7")
    assert a["decisionAsOf"] == "2026-06-01T11:59:02Z" and a["active"] is True
    assert a["baseline"]["directPriorCases"] == A["directPriorCases"]
    assert [{k: x[k] for k in ("account", "device", "linkedAccount", "case")} for x in a["paths"]] == A["devicePaths"]
    assert [c["caseId"] for c in a["exclusions"]["futureCases"]] == A["excluded"]["futureCases"]
    # the same answer at the tiny cutoff
    assert assess(session, "N", "P7", as_of=CUTOFF)["paths"] == a["paths"]


def test_shared_hub_is_excluded_before_expansion(session):
    """A3 shares only PUBLIC with A2 (a K1 account): no path, and PUBLIC is reported as an excluded hub."""
    rows = run_tool(session, "account_device_network", tenant="N", accountId="A3", asOf=CUTOFF,
                    maxDeviceDegree=MAX_DEVICE_DEGREE, limit=100)
    assert [(r["deviceId"], r["hub"], r["caseId"]) for r in rows] == [("PUBLIC", True, None)]
    assert A["excluded"]["sharedDevices"] == ["PUBLIC"]


def test_other_tenants_never_join(session):
    a = assess(session, "N", "P7")
    assert all(x["linkedAccount"] != "XA1" for x in a["paths"])
    rows = run_tool(session, "account_device_network", tenant="X", accountId="XA1", asOf=CUTOFF,
                    maxDeviceDegree=MAX_DEVICE_DEGREE, limit=100)
    assert [(r["deviceId"], r["degree"], r["linkedAccountId"]) for r in rows] == [("D9", 1, None)]


def test_one_candidate_for_p7(session):
    alerts = run_tool(session, "alert_candidates", tenant="N", paymentId="P7")
    assert len(alerts) == A["alertCandidates"] == 1
    assert alerts[0]["caseIds"] == ["K1"] and alerts[0]["status"] == "open"


def test_replay_twice_and_restart_gives_one_transfer_one_candidate(db):
    events = replay.run_events(RUN)
    first = replay.replay(RUN, events, times=2)
    assert [p["accepted"] for p in first["passes"]] == [0, 0]  # the seed already applied them
    assert all(p["duplicate"] == len(events) for p in first["passes"])
    # consumer restart: a new driver and session replays the same events again
    second = replay.replay(RUN, events)
    assert second["passes"][0]["duplicate"] == len(events)
    assert first["alerts"]["opened"] == second["alerts"]["opened"] == 0
    drv, name = driver()
    with drv, drv.session(database=name) as s:
        n = s.run("MATCH (p:Payment {tenant: 'N', id: 'P7'}) RETURN count(p) AS c").single()["c"]
        c = s.run("MATCH (c:AlertCandidate {tenant: 'N', paymentId: 'P7'}) RETURN count(c) AS c").single()["c"]
    assert (n, c) == (1, 1)


def test_reversal_withdraws_status_and_keeps_evidence(db, session):
    try:
        rep = replay.replay(RUN, replay.fixture_events(RUN, "a-reversal"))
        assert rep["passes"][0]["accepted"] == 1 and rep["alerts"]["opened"] == 0
        now = assess(session, "N", "P7", as_of="2026-06-02T00:00:00Z")
        assert now["active"] is False and now["status"] == "payment.reversed"
        assert [h["version"] for h in now["history"]] == [2, 1]
        assert now["paths"]  # the evidence that justified the review is still there
        assert assess(session, "N", "P7", as_of=CUTOFF)["active"] is True  # what was true at the cutoff
        assert session.run("MATCH (:Payment {id: 'P7', version: 2})-[:SUPERSEDES]->(:Payment {id: 'P7', version: 1}) "
                           "RETURN count(*) AS c").single()["c"] == 1
        assert len(run_tool(session, "alert_candidates", tenant="N", paymentId="P7")) == 1
    finally:
        reseed()


@pytest.mark.parametrize("bad,field", [
    ({"amountMinor": "lots"}, "amountMinor"),
    ({"observedAt": "2026-06-01 11:59:02"}, "observedAt"),
    ({"version": "two"}, "version"),
])
def test_malformed_events_are_quarantined(session, bad, field):
    out = apply_events(session, [p7(sourceId="PBAD", id="PBAD", eventId="EBAD") | bad], replay.statements())
    assert (out.accepted, len(out.rejected)) == (0, 1)
    assert out.rejected[0]["code"] == "CF_INVALID" and field in out.rejected[0]["error"]
    assert session.run("MATCH (p:Payment {id: 'PBAD'}) RETURN count(p) AS c").single()["c"] == 0


def test_unknown_table_is_quarantined(session):
    out = apply_events(session, [{"table": "nope", "run": RUN}], replay.statements())
    assert out.rejected[0]["code"] == "CF_INVALID"


def test_missing_endpoint_is_retried_not_dropped(db, session):
    """A payment that arrives before its accounts waits in the retry queue and lands once they exist."""
    run = "atest"
    acct = {"table": "accounts", "tenant": "T", "source": "ledger", "version": 1, "observedAt": "2026-01-01T00:00:00Z",
            "effectiveFrom": "2026-01-01T00:00:00Z", "effectiveTo": None, "run": run}
    try:
        pay = p7(tenant="T", run=run, sourceId="P404", id="P404", eventId="E404", payerId="A404", payeeId="A405")
        out = apply_events(session, [pay, acct | {"sourceId": "A404", "id": "A404"}], replay.statements(), rounds=1)
        assert (out.accepted, len(out.pending)) == (1, 1)  # still missing A405 after one pass: held, not lost
        out = apply_events(session, [pay, acct | {"sourceId": "A405", "id": "A405"}], replay.statements())
        assert (out.accepted, out.retried, len(out.pending)) == (2, 1, 0)
        assert session.run("MATCH (:Account {tenant: 'T', id: 'A404'})-[:SENT]->(:Payment {id: 'P404'})-[:TO]->"
                           "(:Account {id: 'A405'}) RETURN count(*) AS c").single()["c"] == 1
    finally:
        reset(run)


def test_a_key_owned_by_another_run_is_refused(session):
    out = apply_events(session, [p7(run="other-run")], replay.statements())
    assert out.rejected[0]["code"] == "CF_RUN_CLASH"
