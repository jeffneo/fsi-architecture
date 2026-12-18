"""Neo4j connection settings and the local-endpoint guard for write operations (docs/adr/001)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import urlparse

from neo4j import Driver, GraphDatabase

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / "deploy/.env"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "neo4j"}
DATA_DATABASE = "neo4j"
# Phase 8 scenario bundles and adapter applies live in their own database: every run shares tenant N, and the core
# tools filter by tenant, so bundle data in the reference run's database would change the architectures' answers (docs/adr/006).
SCENARIO_DATABASE = os.environ.get("NEO4J_SCENARIO_DATABASE", "scenarios")
PROTECTED_DATABASES = {"system", "tools-storage"}
RUN_PATTERN = re.compile(r"^[a-z][a-z0-9-]{2,31}$")


def _env_file() -> dict[str, str]:
    if not ENV_FILE.exists():
        return {}
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def settings() -> dict[str, str]:
    file = _env_file()
    port = os.environ.get("NEO4J_BOLT_PORT") or file.get("NEO4J_BOLT_PORT") or "7687"
    return {
        "uri": os.environ.get("NEO4J_URI", f"neo4j://127.0.0.1:{port}"),
        "user": os.environ.get("NEO4J_USER", "neo4j"),
        "password": os.environ.get("NEO4J_PASSWORD") or file.get("NEO4J_PASSWORD", ""),
        "database": os.environ.get("NEO4J_DATABASE", DATA_DATABASE),
    }


class UnsafeTarget(RuntimeError):
    pass


def assert_local_write_target(uri: str, database: str) -> None:
    host = urlparse(uri).hostname or ""
    if host not in LOCAL_HOSTS:
        raise UnsafeTarget(f"refusing to write to non-local endpoint {host!r}; allowed: {sorted(LOCAL_HOSTS)}")
    if database in PROTECTED_DATABASES:
        raise UnsafeTarget(f"refusing to write synthetic data to protected database {database!r}")


def assert_run_id(run: str) -> None:
    if not run or not RUN_PATTERN.match(run):
        raise ValueError(f"run ID {run!r} must match {RUN_PATTERN.pattern} (exact ID, no wildcards)")


def driver(write: bool = False, database: str | None = None) -> tuple[Driver, str]:
    s = settings()
    if not s["password"]:
        raise RuntimeError("no Neo4j password: run `make env` or set NEO4J_PASSWORD")
    db = database or s["database"]
    if write:
        assert_local_write_target(s["uri"], db)
    return GraphDatabase.driver(s["uri"], auth=(s["user"], s["password"])), db


def ensure_database(name: str) -> None:
    """Create a local data database if it is missing (Enterprise; used for SCENARIO_DATABASE)."""
    if not re.fullmatch(r"[a-z][a-z0-9-]{2,62}", name) or name == DATA_DATABASE:
        raise UnsafeTarget(f"refusing to create database {name!r}")
    drv, _ = driver(write=True, database=name)
    with drv:
        drv.execute_query(f"CREATE DATABASE `{name}` IF NOT EXISTS WAIT", database_="system")
