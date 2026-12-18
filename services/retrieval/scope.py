"""The trusted caller context the gateway hands the retrieval service, and the only way this service touches Neo4j.

The gateway derives tenant, persona, document scopes and readable labels from the authenticated token and the access
matrix; the request body never sets them. Every tool call is checked here a second time: a tool that touches a label
the persona may not read is refused before it runs, and every call is recorded (toolsCalled in the answer), so a test
can show that retrieved text never changed which tools ran.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from graph.tools import run_tool

GENERATED = Path(__file__).resolve().parents[2] / "graph/generated/tools.json"


@cache
def contract() -> dict:
    return json.loads(GENERATED.read_text())


class NotPermitted(PermissionError):
    pass


@dataclass
class Context:
    tenant: str
    persona: str
    scopes: tuple[str, ...]
    allowed: frozenset[str]
    calls: list[str] = field(default_factory=list)

    @classmethod
    def for_persona(cls, persona: str, tenant: str = "N") -> Context:
        """The context the gateway would build for this persona (tests and the offline demo)."""
        p = contract()["personas"][persona]
        return cls(tenant, persona, tuple(p["documentScopes"]), frozenset(p["allow"]))

    def readable(self, tool_id: str) -> bool:
        return set(contract()["tools"][tool_id]["labels"]) <= self.allowed

    def run(self, session, tool_id: str, **params) -> list[dict]:
        if not self.readable(tool_id):
            missing = sorted(set(contract()["tools"][tool_id]["labels"]) - self.allowed)
            raise NotPermitted(f"persona {self.persona} may not read {missing} (tool {tool_id})")
        if "tenant" in params and params["tenant"] != self.tenant:
            raise NotPermitted("tenant comes from the caller context")
        self.calls.append(tool_id)
        return run_tool(session, tool_id, **params)
