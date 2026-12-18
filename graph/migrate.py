"""Apply constraints and indexes generated from the ontology document. Idempotent.

Usage: python -m graph.migrate [--prune]
  --prune  also drop constraints/indexes that the ontology no longer defines (never touches lookup indexes).
"""

from __future__ import annotations

import sys
import time

from graph.connection import driver
from graph.ontology import Ontology


def migrate(prune: bool = False) -> dict:
    onto = Ontology.load().validate()
    wanted = onto.statements()
    drv, db = driver(write=True)
    with drv:
        existing_c = {r["name"] for r in drv.execute_query("SHOW CONSTRAINTS YIELD name", database_=db).records}
        existing_i = {
            r["name"]
            for r in drv.execute_query(
                "SHOW INDEXES YIELD name, type, owningConstraint WHERE type <> 'LOOKUP' AND owningConstraint IS NULL "
                "RETURN name",
                database_=db,
            ).records
        }
        created = 0
        t0 = time.monotonic()
        for s in wanted:
            if s.name in (existing_c if s.kind == "constraint" else existing_i):
                continue
            drv.execute_query(s.cypher, database_=db)
            created += 1
        dropped = []
        if prune:
            names = {s.name for s in wanted}
            for n in sorted(existing_c - names):
                drv.execute_query(f"DROP CONSTRAINT `{n}` IF EXISTS", database_=db)
                dropped.append(n)
            for n in sorted(existing_i - names):
                drv.execute_query(f"DROP INDEX `{n}` IF EXISTS", database_=db)
                dropped.append(n)
        drv.execute_query("CALL db.awaitIndexes(300)", database_=db)
        extra = sorted((existing_c | existing_i) - {s.name for s in wanted} - set(dropped))
    return {"wanted": len(wanted), "created": created, "dropped": dropped, "unmanaged": extra,
            "seconds": round(time.monotonic() - t0, 1)}


def main(argv: list[str]) -> int:
    res = migrate(prune="--prune" in argv)
    print(f"migrate: {res['wanted']} statements, {res['created']} created, {len(res['dropped'])} dropped "
          f"in {res['seconds']}s")
    if res["unmanaged"]:
        print(f"  not in the ontology (use --prune to drop): {', '.join(res['unmanaged'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
