"""The Spring Boot gateway (make up) against the answer keys and the Python reference implementation, plus its
authorization rules: tenant and purpose from the token, label checks per persona, no client Cypher."""

import json
import os
import urllib.error
import urllib.request

import pytest

from graph.ontology import Ontology
from services.alerts.evaluate import assess
from services.devtoken import mint
from services.exposure.exposure import exposure
from services.ownership.control import control
from tests.golden.conftest import ANSWERS, RUN

pytestmark = pytest.mark.neo4j
BASE = os.environ.get("CF_GATEWAY_URL", "http://127.0.0.1:8090")
STABLE = {"requestId", "snapshotId", "ontologyId", "ontologyVersion", "asOf", "sourceWatermarks", "evidenceIds",
          "exclusions", "stale"}
JUNE1 = "2026-06-01T12:00:00Z"


def call(path, token=None, body=None):
    req = urllib.request.Request(BASE + path, method="POST" if body is not None else "GET",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


@pytest.fixture(scope="module")
def gateway(db):
    try:
        status, _ = call("/health")
    except OSError as e:
        pytest.skip(f"gateway not reachable at {BASE} ({e}); run `make up`")
    assert status == 200


def test_network_matches_answer_key_and_python(gateway, session):
    status, body = call("/cases/P7/network", mint("fraud_analyst"))
    assert status == 200 and STABLE <= set(body)
    assert body["ontologyVersion"] == Ontology.load().doc["version"] and body["snapshotId"] == RUN and body["stale"] is False
    a = ANSWERS["A"]
    assert body["baseline"]["directPriorCases"] == a["directPriorCases"]
    assert [{k: p[k] for k in ("account", "device", "linkedAccount", "case")} for p in body["graph"]["paths"]] \
        == a["devicePaths"]
    assert [c["caseId"] for c in body["exclusions"]["futureCases"]] == a["excluded"]["futureCases"]
    assert len(body["alerts"]) == a["alertCandidates"]
    py = assess(session, "N", "P7")
    assert body["graph"]["paths"] == py["paths"] and body["evidenceIds"] == py["evidenceIds"]
    assert body["exclusions"] == py["exclusions"] and body["asOf"] == py["decisionAsOf"]


def test_control_matches_answer_key_and_python(gateway, session):
    status, body = call(f"/parties/CO/control?asOf={JUNE1}", mint("credit_analyst"))
    assert status == 200 and STABLE <= set(body)
    b = ANSWERS["B"]
    assert body["indirectInterest"] == b["indirectInterest"]
    assert body["verifiedControlPaths"] == b["asOf_2026-06-01"]["verifiedControlPaths"]
    py = control(session, "N", "CO", JUNE1)
    for k in ("indirectInterest", "verifiedControlPaths", "disputedLinks", "unverifiedLinks", "evidenceIds", "paths"):
        assert body[k] == py[k], k


def test_responses_are_deterministic_apart_from_request_id(gateway):
    t = mint("credit_analyst")
    _, one = call(f"/parties/CO/control?asOf={JUNE1}", t)
    _, two = call(f"/parties/CO/control?asOf={JUNE1}", t)
    one.pop("requestId"), two.pop("requestId")
    assert one == two


@pytest.mark.parametrize("persona,path", [
    ("fraud_analyst", f"/parties/CO/control?asOf={JUNE1}"),  # OwnershipAssertion is not a fraud label
    ("credit_analyst", "/cases/P7/network"),                  # devices, cases and payments are not KYC labels
    ("research", "/cases/P7/network"),
    ("data_platform", f"/parties/CO/control?asOf={JUNE1}"),
])
def test_persona_label_rules_refuse_whole_requests(gateway, persona, path):
    status, body = call(path, mint(persona))
    assert status == 403 and body["error"] == "label_denied"


def test_tenant_comes_from_the_token(gateway):
    status, body = call(f"/parties/CO/control?asOf={JUNE1}", mint("credit_analyst", tenant="X"))
    assert status == 200 and body["paths"] == [] and body["indirectInterest"] == []
    status, _ = call("/cases/P7/network", mint("fraud_analyst", tenant="X"))
    assert status == 404


def test_authentication_failures(gateway):
    assert call("/cases/P7/network")[0] == 401
    assert call("/cases/P7/network", "cfdev.e30.AAAA")[0] == 401
    assert call("/cases/P7/network", mint("fraud_analyst", secret="f" * 64))[0] == 401
    assert call("/cases/P7/network", mint("fraud_analyst", minutes=-1))[0] == 401
    status, body = call("/cases/P7/network", mint("fraud_analyst", purpose="kyc"))
    assert status == 403 and body["error"] == "purpose_mismatch"


@pytest.mark.parametrize("path,code", [
    ("/parties/CO/control?asOf=June%201", "bad_as_of"),
    ("/parties/CO/control?asOf=2026-06-01T12:00:00%2B02:00", "bad_as_of"),
    ("/parties/CO%20OR%201=1/control?asOf=2026-06-01T12:00:00Z", "bad_id"),
])
def test_input_validation(gateway, path, code):
    status, body = call(path, mint("credit_analyst"))
    assert status == 400 and body["error"] == code


def test_no_endpoint_accepts_cypher(gateway):
    status, _ = call("/cypher", mint("fraud_analyst"), {"query": "MATCH (n) RETURN n"})
    assert status in (401, 404, 405)


def test_replay_through_the_gateway_matches_python(gateway):
    status, body = call("/demo/replay", mint("fraud_analyst"), {"fixture": "stream", "run": RUN})
    assert status == 200 and STABLE <= set(body)
    assert (body["accepted"], body["duplicate"], body["rejected"], body["pendingRetry"]) == (0, 13, 0, 0)
    assert body["alerts"] == {"opened": 0, "alreadyOpen": 1}
    assert call("/demo/replay", mint("fraud_analyst"), {"fixture": "../../etc", "run": RUN})[0] == 400
    assert call("/demo/replay", mint("fraud_analyst"), {"fixture": "stream", "run": "*"})[0] == 400


# ---------- architecture C ----------
def _exposure_body(body):
    return {k: body[k] for k in ("portfolioId", "snapshot", "currency", "totalMinor", "limitBps", "direct", "groups",
                                 "disputed", "unknown", "review", "breaches", "positions", "reconciliation",
                                 "evidenceIds")}


def test_exposure_matches_answer_key_and_python(gateway, session):
    status, body = call(f"/portfolios/FUND1/exposure?asOf={JUNE1}", mint("portfolio_risk"))
    assert status == 200, body
    assert STABLE <= set(body)
    want = ANSWERS["C"]["asOf_2026-06-01"]
    at = next(g for g in body["groups"] if g["groupId"] == "AT")
    assert (at["valueMinor"], at["bps"], at["members"]) == (want["groupAtlasMinor"], want["groupAtlasBps"],
                                                            want["groupIssuers"])
    py = exposure(session, "N", "FUND1", JUNE1)
    assert _exposure_body(body) == _exposure_body(py)
    assert body["stale"] is False


def test_exposure_refuses_other_personas_and_validates_input(gateway):
    assert call(f"/portfolios/FUND1/exposure?asOf={JUNE1}", mint("fraud_analyst"))[0] == 403
    assert call(f"/portfolios/FUND1/exposure?asOf={JUNE1}", mint("credit_analyst"))[0] == 403
    status, body = call(f"/portfolios/FUND1/exposure?asOf={JUNE1}&snapshot=H1%20OR%201", mint("portfolio_risk"))
    assert (status, body.get("error")) == (400, "bad_id")
    status, body = call("/portfolios/FUND1/exposure?asOf=2026-05-30T00:00:00Z", mint("portfolio_risk"))
    assert (status, body.get("error")) == (404, "no_snapshot")


def test_exposure_tenant_comes_from_the_token(gateway):
    status, body = call(f"/portfolios/FUND1/exposure?asOf={JUNE1}", mint("portfolio_risk", tenant="X"))
    assert (status, body.get("error")) == (404, "no_snapshot")


def _model_runs(db):
    drv, name = db[0], db[1]
    return drv.execute_query("MATCH (m:ModelRun {tenant: 'N'}) RETURN m.id AS id, m.report AS report "
                             "ORDER BY m.observedAt DESC, m.id DESC", database_=name).records


def test_models_compare_serves_the_recorded_run(gateway, db):
    runs = _model_runs(db)
    status, body = call("/models/compare", mint("fraud_analyst"))
    if not runs:  # make history && make models has not been run on this stack
        assert (status, body.get("error")) == (404, "no_model_run")
        return
    assert status == 200 and STABLE <= set(body)
    report = json.loads(runs[0]["report"])
    assert body["modelRunId"] == report["modelRunId"] and body["evidenceIds"] == [f"modelRun:{report['modelRunId']}"]
    for k in ("splits", "reviewBudget", "models", "lift", "modelVersions", "test"):
        assert body[k] == report[k], k
    assert body["snapshotId"] == report["dataRun"] and body["stale"] is False
    status, named = call(f"/models/compare?modelRun={report['modelRunId']}", mint("fraud_analyst"))
    assert status == 200 and named["modelRunId"] == report["modelRunId"]


def test_models_compare_refuses_other_personas_and_validates_input(gateway):
    for persona in ("portfolio_risk", "credit_analyst", "research", "data_platform"):
        assert call("/models/compare", mint(persona))[0] == 403, persona
    status, body = call("/models/compare?modelRun=x%27%20OR%201", mint("fraud_analyst"))
    assert (status, body.get("error")) == (400, "bad_id")
    status, body = call("/models/compare?modelRun=d-none", mint("fraud_analyst"))
    assert (status, body.get("error")) == (404, "no_model_run")
    status, body = call("/models/compare", mint("fraud_analyst", tenant="X"))
    assert (status, body.get("error")) == (404, "no_model_run")
