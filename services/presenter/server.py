"""Console service: serves the analyst console (console/dist), proxies its API calls to the gateway, and holds the
run controls. Loopback only; development tokens only. Not part of the trusted request path: the gateway still
authenticates every call, derives tenant and purpose from the token and authorizes every tool.

  GET  /presenter/status                 run state (read from Neo4j and PostgreSQL), build, gateway health
  GET  /presenter/scenes                 the architecture catalog and walkthrough steps (services/presenter/scenes.py)
  POST /presenter/token     {persona}    a development token for one persona (the dev token stub, like make token)
  GET  /presenter/baseline/<A..G>[?asOf] the incumbent method's answer for the architecture (services/demo.py); B and C
                                         take the as-of clock's time
  GET  /presenter/integrations           live probes and the manifest inventory
  POST /presenter/state/<state>          reset, then reach one of controls.STATES (the walkthrough's "Go")
  POST /presenter/reset | /presenter/correct | /presenter/faults/pause-ingestion | /presenter/faults/resume-ingestion
       | /presenter/faults/remove-filing
  GET  /presenter/recordings[/<id>]      recorded runs (make record)
  *    /api/<path>                       proxied to the gateway with the caller's Authorization header

Requests must name a loopback Host (DNS rebinding), and every POST must carry X-CF-Presenter: 1, which a page on
another origin cannot send without a CORS preflight this service never grants.

Usage: python -m services.presenter.server --run demo42 [--port 8089]     (make console)
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import sys
import time
import traceback
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from graph.connection import _env_file, assert_run_id
from services.devtoken import mint
from services.presenter import controls, integrations, record, scenes

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "console/dist"
MAX_BODY = 16_384
LOOPBACK = {"127.0.0.1", "localhost", "[::1]"}
SCENE = re.compile(r"^/presenter/baseline/([A-G])$")
AS_OF = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
RECORDING = re.compile(r"^/presenter/recordings/(\d{8}T\d{6}Z-[0-9a-z]{7})$")
CONTROLS = {"/presenter/reset": controls.reset, "/presenter/correct": controls.correct,
            "/presenter/faults/pause-ingestion": controls.pause,
            "/presenter/faults/resume-ingestion": controls.resume,
            "/presenter/faults/remove-filing": controls.remove_filing}


def gateway_url() -> str:
    port = os.environ.get("GATEWAY_PORT") or _env_file().get("GATEWAY_PORT") or "8090"
    url = os.environ.get("CF_GATEWAY_URL", f"http://127.0.0.1:{port}").rstrip("/")
    if not re.match(r"^http://(127\.0\.0\.1|localhost)(:\d+)?$", url):
        raise SystemExit(f"refusing non-local gateway {url!r}")
    return url


def loopback_host(host: str | None) -> bool:
    if not host:
        return False
    name = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
    return name in LOOPBACK


class Presenter:
    def __init__(self, run: str, gateway: str):
        assert_run_id(run)
        self.run, self.gateway = run, gateway
        self.catalog = scenes.catalog(run)
        self.personas = sorted({p for s in self.catalog["scenes"] for p in s["personas"]})

    def status(self) -> dict:
        try:
            with urllib.request.urlopen(self.gateway + "/health", timeout=3) as r:
                gw = {"up": True, **json.loads(r.read())}
        except (OSError, ValueError) as e:
            gw = {"up": False, "error": str(e)[:200]}
        return {"mode": "live", "run": self.run, "build": record.build(), "gateway": gw,
                "checkedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **controls.status(self.run)}

    def token(self, body: dict) -> dict:
        persona = body.get("persona")
        if persona not in self.personas:
            raise ValueError(f"persona must be one of {self.personas}")
        return {"persona": persona, "tenant": "N", "token": mint(persona, "N", minutes=60), "minutes": 60}


def handler(p: Presenter):
    class H(BaseHTTPRequestHandler):
        server_version = "cf-presenter"

        def log_message(self, fmt, *args):  # one line per request on stderr, without the default noise
            sys.stderr.write(f"console {self.command} {self.path.split('?')[0]} {args[1] if len(args) > 1 else ''}\n")

        def _send(self, code: int, data: bytes, ctype: str = "application/json", extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj, default=str).encode())

        def _guard(self) -> bool:
            if not loopback_host(self.headers.get("Host")):
                self._json(403, {"error": "forbidden_host", "message": "the console service answers loopback hosts only"})
                return False
            if self.command == "POST" and self.headers.get("X-CF-Presenter") != "1":
                self._json(403, {"error": "missing_presenter_header"})
                return False
            return True

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise ValueError("request body too large")
            return self.rfile.read(n) if n else b""

        def _proxy(self):
            path = self.path[len("/api"):]
            if not path.startswith("/") or ".." in path:
                return self._json(400, {"error": "bad_path"})
            headers = {"Content-Type": "application/json"}
            if self.headers.get("Authorization"):
                headers["Authorization"] = self.headers["Authorization"]
            data = self._body() if self.command == "POST" else None
            req = urllib.request.Request(p.gateway + path, data=data, method=self.command, headers=headers)
            t0 = time.perf_counter()
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    code, raw = r.status, r.read()
            except urllib.error.HTTPError as e:
                code, raw = e.code, e.read()
            except OSError as e:
                return self._json(502, {"error": "gateway_unreachable", "message": f"{p.gateway}: {e}"})
            self._send(code, raw, extra={"X-CF-Backend": "live", "X-CF-Gateway-Ms":
                                         str(round((time.perf_counter() - t0) * 1000))})

        def _static(self):
            rel = self.path.split("?")[0].lstrip("/") or "index.html"
            f = (DIST / rel).resolve()
            if not f.is_relative_to(DIST.resolve()) or not f.is_file():
                f = DIST / "index.html"  # single-page app: the console routes the rest
            if not f.is_file():
                return self._send(503, b"Console not built: run make console-build (or make console-dev for the "
                                       b"Vite dev server)\n", "text/plain; charset=utf-8")
            self._send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")

        def do_GET(self):
            if not self._guard():
                return
            path = self.path.split("?")[0]
            try:
                if path.startswith("/api/"):
                    return self._proxy()
                if path == "/presenter/status":
                    return self._json(200, p.status())
                if path == "/presenter/scenes":
                    return self._json(200, p.catalog)
                if path == "/presenter/integrations":
                    return self._json(200, integrations.health())
                if path == "/presenter/recordings":
                    return self._json(200, {"recordings": record.available()})
                if m := RECORDING.match(path):
                    f = record.RECORDINGS / m.group(1) / "recording.json"
                    return self._send(200, f.read_bytes()) if f.is_file() else self._json(404, {"error": "not_found"})
                if m := SCENE.match(path):
                    as_of = parse_qs(urlparse(self.path).query).get("asOf", [None])[0]
                    if as_of is not None and not AS_OF.match(as_of):
                        return self._json(400, {"error": "bad_as_of"})
                    return self._json(200, record.baseline(m.group(1), p.run, as_of))
                if path.startswith("/presenter/"):
                    return self._json(404, {"error": "not_found"})
                return self._static()
            except Exception as e:  # noqa: BLE001 - reported to the console, which shows it on the screen
                traceback.print_exc()
                return self._json(500, {"error": "presenter_failed", "message": f"{type(e).__name__}: {e}"})

        def do_POST(self):
            if not self._guard():
                return
            path = self.path.split("?")[0]
            try:
                if path.startswith("/api/"):
                    return self._proxy()
                if path == "/presenter/token":
                    return self._json(200, p.token(json.loads(self._body() or b"{}")))
                if path in CONTROLS:
                    op = CONTROLS[path](p.run)
                    return self._json(200, {**op, "status": controls.status(p.run)})
                if path.startswith("/presenter/state/"):
                    ops = controls.enter(p.run, path.rsplit("/", 1)[1])
                    return self._json(200, {"operations": ops, "status": controls.status(p.run)})
                return self._json(404, {"error": "not_found"})
            except (ValueError, controls.ControlError) as e:
                return self._json(400, {"error": "bad_request", "message": str(e)})
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                return self._json(500, {"error": "presenter_failed", "message": f"{type(e).__name__}: {e}"})

    return H


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PRESENTER_PORT") or
                                                    _env_file().get("PRESENTER_PORT") or 8089))
    a = ap.parse_args(argv)
    p = Presenter(a.run, gateway_url())
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), handler(p))
    print(f"console service: http://127.0.0.1:{a.port}/ (run {a.run}, gateway {p.gateway}); console from {DIST}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
