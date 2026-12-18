"""`make demo SCENE=A|B`: the scene's question, the baseline's answer and the graph's answer, from the seeded run,
through the same canonical tools the gateway uses. Read-only: run `make seed` first.

  A  payment P7 at decision time: direct prior-case lookup beside the two-hop device expansion
  B  who controls CO on 2026-06-01: recursive SQL over the system of record beside the bounded graph traversal
"""

from __future__ import annotations

import argparse
import json
import sys

from graph.connection import driver
from services.alerts.evaluate import assess
from services.ownership.control import control

AS_OF_B = "2026-06-01T00:00:00Z"


def scene_a(s) -> dict:
    a = assess(s, "N", "P7")
    if a is None:
        raise SystemExit("P7 is not in the graph: run `make seed`")
    return {"question": "Should payment P7 (A1 -> A9) be held for review?",
            "decisionAsOf": a["decisionAsOf"],
            "baseline": {"method": "direct prior-case lookup on the payer", **a["baseline"]},
            "graph": {"method": "two-hop device expansion, hubs excluded before expansion", "paths": a["paths"],
                      "exclusions": a["exclusions"]},
            "evidenceIds": a["evidenceIds"]}


def scene_b(s) -> dict:
    from adapters.T07_postgresql import sync

    try:
        base = sync.baseline("N", "CO", AS_OF_B)
    except Exception as e:  # noqa: BLE001 - the baseline is optional for the demo
        base = {"unavailable": str(e)}
    return {"question": f"Who ultimately controls CO as of {AS_OF_B}?",
            "baseline": {"method": "recursive SQL over PostgreSQL ownership rows (6 hops)", "rows": base},
            "graph": {"method": "bounded traversal over bitemporal ownership assertions",
                      **control(s, "N", "CO", AS_OF_B)}}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scene", required=True, choices=["A", "B"])
    a = ap.parse_args(argv)
    drv, db = driver()
    with drv, drv.session(database=db) as s:
        out = scene_a(s) if a.scene == "A" else scene_b(s)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
