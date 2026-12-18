"""Which business definition a computation uses (architecture G). The gateway mirrors this in Java (Definitions.java).

A caller may name a loaded definition (e.g. cf-control@2). Unasked, the one approved definition known at asOf
applies. Never switch silently: every answer that depends on the definition states which one it used, a requested
definition that is not loaded is refused, and no approved definition (or more than one) is an error, not a guess.
"""

from __future__ import annotations

import re

from graph.tools import run_tool

ONTOLOGY_ID = "cf-control"
DEFINITION_ID = re.compile(r"^[A-Za-z0-9_-]{1,48}@[0-9]{1,6}$")


class DefinitionError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def available(session, tenant: str, as_of: str, ontology_id: str = ONTOLOGY_ID) -> list[dict]:
    return run_tool(session, "ontology_versions", tenant=tenant, ontologyId=ontology_id, asOf=as_of)


def choose(rows: list[dict], as_of: str, requested: str | None = None) -> dict:
    """Pure choice over ontology_versions rows."""
    if requested:
        if not DEFINITION_ID.match(requested):
            raise DefinitionError("bad_definition", "definition must look like cf-control@1")
        for r in rows:
            if r["definitionId"] == requested:
                return r
        raise DefinitionError("unknown_definition", f"definition {requested} is not loaded as of {as_of}; loaded: "
                                                    f"{[r['definitionId'] for r in rows]}")
    approved = [r for r in rows if r["status"] == "approved"]
    if len(approved) != 1:
        raise DefinitionError("no_approved_definition",
                              f"{len(approved)} approved definitions of {ONTOLOGY_ID} as of {as_of}; name one")
    return approved[0]


def resolve(session, tenant: str, as_of: str, requested: str | None = None) -> dict:
    return choose(available(session, tenant, as_of), as_of, requested)


def stated(d: dict) -> dict:
    """The definition as every dependent response states it."""
    return {k: d[k] for k in ("definitionId", "ontologyId", "version", "status", "summary", "controlRule",
                              "thresholdBps", "contentHash")}
