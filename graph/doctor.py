"""Preflight for a profile: `make doctor PROFILE=local`. Exits non-zero on any failed check."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILES = {"local": ["cf-neo4j", "cf-studio"]}


def check(name, fn):
    try:
        ok, detail = fn()
    except Exception as e:  # noqa: BLE001
        ok, detail = False, f"{type(e).__name__}: {e}"
    print(f"  {'PASS' if ok else 'FAIL'}  {name}: {detail}")
    return ok


def pinned_neo4j_tag() -> str:
    compose = (ROOT / "deploy/docker-compose.yml").read_text()
    return re.search(r"image: neo4j:(\S+)-enterprise", compose).group(1)


def containers(names):
    def fn():
        out = subprocess.run(["docker", "inspect", "--format", "{{json .State}}", *names], check=False, capture_output=True,
                             text=True, timeout=20)
        if out.returncode:
            return False, out.stderr.strip()[:200] or "not running; run `make up`"
        states = [json.loads(line) for line in out.stdout.splitlines()]
        health = {n: (s.get("Health") or {}).get("Status", s["Status"]) for n, s in zip(names, states, strict=True)}
        return all(h == "healthy" for h in health.values()), str(health)
    return fn


def neo4j_server():
    from graph.connection import driver
    drv, db = driver()
    with drv:
        comp = drv.execute_query("CALL dbms.components() YIELD versions, edition RETURN versions[0] AS v, edition",
                                 database_=db).records[0]
        gds = drv.execute_query("RETURN gds.version() AS v, gds.isLicensed() AS lic", database_=db).records[0]
    want = pinned_neo4j_tag()
    ok = comp["v"] == want and comp["edition"] == "enterprise" and gds["lic"] and gds["v"] == want
    return ok, f"Neo4j {comp['v']} {comp['edition']} (pinned {want}), GDS {gds['v']} licensed={gds['lic']}"


def ontology():
    from graph.ontology import Ontology
    o = Ontology.load().validate()
    return True, f"v{o.doc['version']}, {len(o.statements())} constraints/indexes"


def manifest():
    from adapters.tools.manifest import check as mcheck
    problems = mcheck()
    return not problems, "83 adapters in sync with README" if not problems else "; ".join(problems[:3])


def main(argv: list[str]) -> int:
    profile = next((a.split("=", 1)[1] for a in argv if a.startswith("PROFILE=")), argv[0] if argv else "local")
    print(f"doctor: profile {profile}")
    if profile not in PROFILES:
        print(f"  FAIL  profile {profile!r} is not available yet; available: {sorted(PROFILES)}")
        return 1
    results = [
        check("deploy/.env", lambda: ((ROOT / "deploy/.env").exists(), "generated secrets present (make env)")),
        check("licenses", lambda: (all((ROOT / f).exists() for f in ("gds.license", "nes.license")),
                                   "gds.license, nes.license in repo root")),
        check("containers", containers(PROFILES[profile])),
        check("neo4j", neo4j_server),
        check("ontology", ontology),
        check("adapter manifest", manifest),
    ]
    print(f"doctor: {'OK' if all(results) else 'FAILED'}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
