"""Integration health for the console: live probes of the local backends beside the manifest inventory
(console/generated/integrations.json, generated from adapters/manifest.yaml by `make inventory`).

A probe says whether a running product answered just now, and which version it reports. It never changes a manifest
status: `live verified` is earned by a contract test against that exact version, not by a health check (README
"Acceptance boundary"). Every endpoint is loopback; ports come from deploy/.env like everywhere else.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from graph.connection import _env_file

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = ROOT / "console/generated/integrations.json"


def _port(key: str, default: int) -> int:
    return int(os.environ.get(key) or _env_file().get(key) or default)


def _http(url: str, timeout: float = 3.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        raw = r.read(65536)
    try:
        return json.loads(raw)
    except ValueError:
        return {}


def _neo4j() -> str:
    from graph.connection import driver

    drv, db = driver()
    with drv:
        rec = drv.execute_query("CALL dbms.components() YIELD versions, edition RETURN versions[0] AS v, edition AS e",
                                database_=db).records[0]
    return f"Neo4j {rec['v']} {rec['e']}"


def _postgres() -> str:
    from adapters.T07_postgresql import sync

    with sync.connect() as c:
        return c.execute("SHOW server_version").fetchone()[0].split()[0]


def _retrieval(port: int) -> str:
    """Not published on the host in compose (only the gateway calls it): fall back to the container's health check."""
    try:
        return "embedder {}".format(_http(f"http://127.0.0.1:{port}/health").get("embedder", "?"))
    except OSError:
        out = subprocess.run(["docker", "inspect", "--format", "{{.State.Health.Status}}", "cf-retrieval"],
                             check=False, capture_output=True, text=True, timeout=5)
        status = out.stdout.strip()
        if status != "healthy":
            raise RuntimeError(f"container cf-retrieval health: {status or out.stderr.strip()[:120]}") from None
        return "internal only; container health check: healthy"


def probes() -> list[dict]:
    gw, rt = _port("GATEWAY_PORT", 8090), _port("RETRIEVAL_PORT", 8091)
    fga, trino, dh = _port("OPENFGA_PORT", 8095), _port("TRINO_PORT", 8096), _port("DATAHUB_GMS_PORT", 8097)
    connect, studio = _port("CONNECT_PORT", 8083), _port("NES_PORT", 8080)
    return [
        {"id": "neo4j", "name": "Neo4j Enterprise", "tids": ["T71", "T81"], "profile": "local", "check": _neo4j},
        {"id": "postgres", "name": "PostgreSQL (system of record)", "tids": ["T07"], "profile": "local",
         "check": _postgres},
        {"id": "gateway", "name": "API gateway (Spring Boot)", "tids": ["T02", "T03"], "profile": "local",
         "check": lambda: "mode {mode}, ontology {ontologyVersion}".format(
             **_http(f"http://127.0.0.1:{gw}/health"))},
        {"id": "retrieval", "name": "Retrieval service (GraphRAG)", "tids": ["T06", "T69"], "profile": "local",
         "check": lambda: _retrieval(rt)},
        {"id": "openfga", "name": "OpenFGA", "tids": ["T80"], "profile": "local",
         "check": lambda: _http(f"http://127.0.0.1:{fga}/healthz").get("status", "SERVING")},
        {"id": "trino", "name": "Trino", "tids": ["T77"], "profile": "flagship",
         "check": lambda: "Trino {}".format(_http(f"http://127.0.0.1:{trino}/v1/info").get("nodeVersion", {})
                                             .get("version", "?"))},
        {"id": "kafka-connect", "name": "Kafka Connect (Neo4j sink)", "tids": ["T05"], "profile": "flagship",
         "check": lambda: "Connect {}".format(_http(f"http://127.0.0.1:{connect}/").get("version", "?"))},
        {"id": "datahub", "name": "DataHub GMS", "tids": ["T79"], "profile": "datahub",
         "check": lambda: "DataHub {}".format(_http(f"http://127.0.0.1:{dh}/config").get("versions", {})
                                              .get("acryldata/datahub", {}).get("version", "?"))},
        {"id": "studio", "name": "Neo4j Studio", "tids": [], "profile": "local",
         "check": lambda: (_http(f"http://127.0.0.1:{studio}/"), "up")[1]},
    ]


def _run(p: dict) -> dict:
    t0 = time.perf_counter()
    try:
        detail, up = str(p["check"]()), True
    except Exception as e:  # noqa: BLE001 - a probe reports any failure as down, with the reason
        detail, up = f"{type(e).__name__}: {e}"[:200], False
    return {k: v for k, v in p.items() if k != "check"} | {
        "up": up, "detail": detail, "ms": round((time.perf_counter() - t0) * 1000)}


def health() -> dict:
    with ThreadPoolExecutor(max_workers=8) as ex:
        live = list(ex.map(_run, probes()))
    inv = json.loads(INVENTORY.read_text())
    return {"checkedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "live": live,
            "inventory": inv["integrations"], "generatedFrom": inv["generatedFrom"]}
