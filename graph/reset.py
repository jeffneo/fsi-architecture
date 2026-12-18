"""Delete exactly one synthetic run from the local data database.

Refuses: missing or malformed run IDs, non-local endpoints, and the system / tools-storage databases.
Generated files and evidence are preserved.

Usage: python -m graph.reset --run demo42
"""

from __future__ import annotations

import argparse
import sys

from graph.connection import UnsafeTarget, assert_run_id, driver


def reset(run: str, database: str | None = None) -> dict:
    assert_run_id(run)
    drv, db = driver(write=True, database=database)
    with drv:
        before = drv.execute_query("MATCH (n) WHERE n.run = $run RETURN count(n) AS c", run=run,
                                   database_=db).records[0]["c"]
        with drv.session(database=db) as s:
            s.run("MATCH (n) WHERE n.run = $run CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 1000 ROWS",
                  run=run).consume()
            s.run("MATCH ()-[r]->() WHERE r.run = $run CALL (r) { DELETE r } IN TRANSACTIONS OF 1000 ROWS",
                  run=run).consume()
        after = drv.execute_query("MATCH (n) WHERE n.run = $run RETURN count(n) AS c", run=run,
                                  database_=db).records[0]["c"]
    return {"run": run, "database": db, "deleted": before - after, "remaining": after}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, help="exact run ID to delete")
    a = ap.parse_args(argv)
    try:
        res = reset(a.run)
    except (ValueError, UnsafeTarget) as e:
        print(f"reset: refused: {e}", file=sys.stderr)
        return 2
    print(f"reset: run {res['run']} in database {res['database']}: {res['deleted']} nodes deleted, "
          f"{res['remaining']} remaining")
    return 0 if res["remaining"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
