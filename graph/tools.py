"""Run the ontology's canonical tools: the only queries services and jobs may issue (docs/adr/000).

Parameters are checked against the tool's declared types before the query runs; unknown or missing parameters fail.
"""

from __future__ import annotations

from functools import cache

from graph.ontology import Ontology


def _ok(v, t: str) -> bool:
    if t.startswith("LIST<"):
        return isinstance(v, list) and all(_ok(x, t[5:-1]) for x in v)
    if t == "BOOLEAN":
        return isinstance(v, bool)
    if t == "INTEGER":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "FLOAT":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, str)


class ToolError(ValueError):
    pass


@cache
def _onto() -> Ontology:
    return Ontology.load().validate()


def check_params(tool_id: str, params: dict) -> dict:
    tool = _onto().all_tools().get(tool_id)
    if tool is None:
        raise ToolError(f"unknown tool {tool_id!r}")
    declared = tool.get("parameters", {})
    if set(params) != set(declared):
        raise ToolError(f"tool {tool_id}: parameters {sorted(params)} != declared {sorted(declared)}")
    for name, spec in declared.items():
        if not _ok(params[name], spec["type"]):
            raise ToolError(f"tool {tool_id}: parameter {name} must be {spec['type']}, got {type(params[name]).__name__}")
    return tool


def run_tool(session, tool_id: str, **params) -> list[dict]:
    tool = check_params(tool_id, params)
    q = tool["query"]
    if tool["type"] == "CANONICAL_WRITE_QUERY":
        return session.execute_write(lambda tx: tx.run(q, params).data())
    return session.execute_read(lambda tx: tx.run(q, params).data())
