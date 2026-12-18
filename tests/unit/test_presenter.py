"""Console service pieces that need no services: the request guard (loopback Host, the X-CF-Presenter header), input
checks, the gateway proxy when the gateway is down, the architecture catalog against the walkthrough steps, and the
recording keys the console must build the same way (console/src/graph.test.ts holds the TypeScript side)."""

import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from services.presenter import controls, record, scenes, server

CLOSED_GATEWAY = "http://127.0.0.1:9"  # discard port: nothing listens there on a developer machine or in CI


@pytest.fixture(scope="module")
def presenter():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.handler(server.Presenter("demo42", CLOSED_GATEWAY)))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def call(port, method, path, body=None, host=None, presenter_header=True):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": host or f"127.0.0.1:{port}"}
    if method == "POST" and presenter_header:
        headers["X-CF-Presenter"] = "1"
    data = json.dumps(body).encode() if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=headers)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        return r.status, json.loads(raw)
    except ValueError:
        return r.status, raw


# ---------- request guard ----------
@pytest.mark.parametrize("host", ["evil.example", "evil.example:8089", "127.0.0.1.evil.example", "10.0.0.5:8089"])
def test_foreign_hosts_are_refused(presenter, host):
    code, body = call(presenter, "GET", "/presenter/scenes", host=host)
    assert code == 403 and body["error"] == "forbidden_host"


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost:8089", "[::1]:8089"])
def test_loopback_hosts_are_accepted(host):
    assert server.loopback_host(host)


def test_posts_need_the_presenter_header(presenter):
    code, body = call(presenter, "POST", "/presenter/reset", {}, presenter_header=False)
    assert code == 403 and body["error"] == "missing_presenter_header"


# ---------- input checks ----------
def test_tokens_only_for_the_scene_personas(presenter):
    code, body = call(presenter, "POST", "/presenter/token", {"persona": "admin"})
    assert code == 400 and "persona must be one of" in body["message"]


def test_baseline_as_of_must_be_a_utc_instant(presenter):
    code, body = call(presenter, "GET", "/presenter/baseline/C?asOf=2026-06-03'%20OR%201=1")
    assert code == 400 and body["error"] == "bad_as_of"
    code, _ = call(presenter, "GET", "/presenter/baseline/Q")
    assert code == 404


@pytest.mark.parametrize("path", ["/presenter/recordings/..%2F..%2Fdeploy%2F.env", "/presenter/recordings/latest",
                                  "/presenter/recordings/20990101T000000Z-0000000"])
def test_recordings_are_looked_up_by_id_only(presenter, path):
    code, _ = call(presenter, "GET", path)
    assert code == 404


def test_unknown_control_is_not_found(presenter):
    code, _ = call(presenter, "POST", "/presenter/faults/drop-database", {})
    assert code == 404


def test_unknown_state_is_refused_before_anything_changes():
    with pytest.raises(controls.ControlError, match="state must be one of"):
        controls.enter("demo42", "on-fire")


# ---------- gateway proxy ----------
def test_gateway_down_is_reported_not_hidden(presenter):
    code, body = call(presenter, "GET", "/api/health")
    assert code == 502 and body["error"] == "gateway_unreachable"


def test_proxy_refuses_path_tricks(presenter):
    code, body = call(presenter, "GET", "/api/../presenter/status")
    assert code == 400 and body["error"] == "bad_path"


@pytest.mark.parametrize("url", ["http://gateway.example:8090", "https://127.0.0.1:8090", "http://10.1.2.3:8090"])
def test_gateway_must_be_local(monkeypatch, url):
    monkeypatch.setenv("CF_GATEWAY_URL", url)
    with pytest.raises(SystemExit, match="refusing non-local gateway"):
        server.gateway_url()


def test_static_files_stay_inside_the_console_build(presenter):
    code, body = call(presenter, "GET", "/../../deploy/.env")
    assert code in (200, 503)  # the console's index.html, or the "console not built" hint
    assert b"PASSWORD" not in (body if isinstance(body, bytes) else json.dumps(body).encode())


# ---------- the catalog and the walkthrough ----------
def test_every_runbook_step_names_a_view_and_a_state():
    cat = scenes.catalog("demo42")
    vs = scenes.views(cat)
    ids = {s["id"] for s in cat["scenes"]}
    assert [s["id"] for s in cat["scenes"]] == list("ABCDEFG")
    assert cat["states"] == list(controls.STATES)
    for step in cat["runbook"]:
        assert step["scene"] in ids and step["state"] in controls.STATES, step["at"]
        for check in [step, *step.get("also", [])]:
            assert check["view"] in vs, check["view"]
            assert check["expect"], check["view"]
            for path, _ in check["expect"]:
                assert path and " " not in path


def test_views_use_only_scene_personas_and_gateway_paths():
    cat = scenes.catalog("demo42")
    for s in cat["scenes"]:
        for v in s["views"]:
            assert v["persona"] in s["personas"], v["id"]
            assert v["path"].startswith("/") and ".." not in v["path"], v["id"]
            assert v["method"] in ("GET", "POST"), v["id"]


def test_pick_reads_paths_lengths_and_selections():
    doc = {"groups": [{"groupId": "AT", "bps": 5000}, {"groupId": "ZZ", "bps": 1000}],
           "paths": [["AT", "BR", "CO"]], "stale": False}
    assert scenes.pick(doc, "groups.groupId=AT.bps") == 5000
    assert scenes.pick(doc, "groups.#") == 2
    assert scenes.pick(doc, "paths.0") == ["AT", "BR", "CO"]
    assert scenes.pick(doc, "groups.groupId=XX.bps") is None
    assert scenes.pick(doc, "stale") is False


def test_request_keys_match_the_console():
    body = {"retrieval": "graph", "question": "Why?", "asOf": "2026-06-01T12:00:00Z"}
    assert scenes.request_key("original", "research", "POST", "/research/ask", body) == (
        'original|research|POST /research/ask|{"asOf":"2026-06-01T12:00:00Z","question":"Why?","retrieval":"graph"}')
    assert scenes.request_key("paused", "portfolio_risk", "GET", "/x?a=1", None) == "paused|portfolio_risk|GET /x?a=1|"


def test_baseline_keys_follow_the_as_of_clock_for_b_and_c():
    by_id = {s["id"]: s for s in scenes.catalog("demo42")["scenes"]}
    for sid in ("B", "C"):
        keys = record.baseline_keys(by_id[sid])
        assert len(keys) == 2 and all(k == f"{sid}@{a}" for k, a in keys), keys
    assert record.baseline_keys(by_id["F"]) == [("F", None)]
