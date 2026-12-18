"""`make ontology-diff`: GET /ontology/diff from the gateway (make up) as the portfolio_risk persona, summarized.

The gateway computes the diff (OntologyDiff.java): changed concepts, constraints, canonical queries and Ossie metrics
from the definitions' Ossie documents, and every architecture's probe answer under both definitions, with whether it moved.

Usage: uv run python -m services.ontology_diff --from cf-control@1 --to cf-control@2 --as-of 2026-06-03T00:00:00Z
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

from services.devtoken import mint

BASE = os.environ.get("CF_GATEWAY_URL", "http://127.0.0.1:8090")


def fetch(frm: str, to: str, as_of: str, tenant: str = "N", persona: str = "portfolio_risk") -> tuple[int, dict]:
    q = urllib.parse.urlencode({"from": frm, "to": to, "asOf": as_of})
    req = urllib.request.Request(f"{BASE}/ontology/diff?{q}",
                                 headers={"Authorization": f"Bearer {mint(persona, tenant)}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def summary(b: dict) -> dict:
    return {
        "from": {k: b["from"][k] for k in ("definitionId", "status", "summary")},
        "to": {k: b["to"][k] for k in ("definitionId", "status", "summary")},
        "asOf": b["asOf"],
        "changed": {k: [c["name"] for c in v] for k, v in b["changes"].items()},
        "moved": b["moved"], "unmoved": b["unmoved"],
        "results": {r["scene"]: ({"from": r["from"]["result"], "to": r["to"]["result"]} if r["readsDefinition"]
                                 else r["note"]) for r in b["results"]},
        "lossyConversions": {k: len(v) for k, v in b["exclusions"]["lossyConversions"].items()},
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="frm", default="cf-control@1")
    ap.add_argument("--to", default="cf-control@2")
    ap.add_argument("--as-of", default="2026-06-03T00:00:00Z")
    ap.add_argument("--full", action="store_true", help="print the whole response")
    a = ap.parse_args(argv)
    try:
        status, b = fetch(a.frm, a.to, a.as_of)
    except OSError as e:
        print(f"gateway not reachable at {BASE} ({e}); run make up", file=sys.stderr)
        return 2
    if status != 200:
        print(json.dumps({"status": status, **b}, indent=2))
        return 1
    print(json.dumps(b if a.full else summary(b), indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
