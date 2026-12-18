"""Shared sink statements for feed tables (contracts/feeds.yaml).

One Cypher statement per feed table is generated from the ontology's data_source_mappings, the same mappings the file
loader executes. Every runner binds one event to `__value` and runs that statement:
- the local outbox poller (architecture B, adapters/T07_postgresql),
- the local deterministic event replay (architecture A, adapters/T05_kafka/replay.py),
- the Neo4j Kafka sink connector, whose per-topic statement dispatches on `__value.table` (flagship profile).

An event is one envelope row: {"table": <table>, <column>: <value>, ...}. A statement first collects problems and
writes only when there are none, so a data problem never throws (a thrown error would kill the Kafka connector task):
  CF_INVALID           malformed or missing required value  -> rejected / quarantined
  CF_RUN_CLASH         key owned by another run             -> rejected / quarantined
  CF_MISSING_ENDPOINT  a relationship end is absent         -> retried (out-of-order delivery)
The local form returns `existed` (true: already applied, a duplicate delivery) and `problems`. The connector form parks
an event with problems as a SinkIssue node (tenant _platform) that adapters/T05_kafka/kafka.py retries or quarantines.
Database constraints remain as a backstop; a constraint violation is an error, not a data path.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from graph.load import LoadError, convert
from graph.ontology import Ontology

ROOT = Path(__file__).resolve().parents[1]
FEEDS_PATH = ROOT / "contracts/feeds.yaml"
LOCAL_BIND = "WITH $event AS __value\n"  # the Kafka connector binds __value itself
_TZ = r"'^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(\\.\\d+)?(Z|[+-]\\d{2}:\\d{2})$'"


def feeds() -> dict:
    return yaml.safe_load(FEEDS_PATH.read_text())


def feed_tables() -> dict[str, str]:
    """table -> feed id, in feed order."""
    return {t: fid for fid, f in feeds()["feeds"].items() for t in f["tables"]}


def _conv(expr: str, typ: str) -> str:
    return {"INTEGER": f"toInteger({expr})", "BOOLEAN": f"toBoolean({expr})", "FLOAT": f"toFloat({expr})",
            "ZONED DATETIME": f"datetime({expr})", "DATE": f"date({expr})"}.get(typ, expr)


def _checks(expr: str, typ: str, prop: dict, what: str) -> list[str]:
    """Cypher expressions that evaluate to a problem string, or null when the value is acceptable."""
    conds = []
    if prop.get("must_exist"):
        conds.append(f"{expr} IS NULL")
    if typ in ("INTEGER", "BOOLEAN", "FLOAT"):
        conds.append(f"{expr} IS NOT NULL AND {_conv(expr, typ)} IS NULL")
    elif typ == "ZONED DATETIME":
        conds.append(f"{expr} IS NOT NULL AND NOT toString({expr}) =~ {_TZ}")
    if prop.get("one_of"):
        conds.append(f"{expr} IS NOT NULL AND NOT {expr} IN {json.dumps(prop['one_of'])}")
    return [f"CASE WHEN {c} THEN 'CF_INVALID {what}: ' + coalesce(toString({expr}), 'null') END" for c in conds]


def _map(pairs: list[tuple[str, str]]) -> str:
    return "{" + ", ".join(f"`{k}`: {v}" for k, v in pairs) + "}"


def column_types(onto: Ontology, table: str) -> dict[str, tuple[str, dict]]:
    """column -> (ontology type, property definition) for every mapped column of a table."""
    out: dict[str, tuple[str, dict]] = {}
    for m in onto.mappings("seed"):
        if m["table"] != table:
            continue
        if m["type"] == "NODE":
            props = onto.nodes[m["node"]]["properties"]
        else:
            rel = onto.relationships[m["relationship"]]
            props = rel.get("properties", {})
            for side in ("from", "to"):
                nprops = onto.nodes[rel[side]["node"]]["properties"]
                for x in m[f"{side}_node_identifier"]:
                    p = nprops[x["node_property"]]
                    out.setdefault(x["relationship_column"], (p.get("type", "STRING"), {}))
        for pname, pm in m["properties"].items():
            p = props[pname]
            out[pm["column"]] = (p.get("type", "STRING"), p)
    return out


def _body(onto: Ontology, table: str) -> list[str]:
    """Lines after `WITH __value AS e`: problem collection, then the guarded writes. Leaves e, existed, problems."""
    maps = [m for m in onto.mappings("seed") if m["table"] == table]
    if not maps:
        raise KeyError(f"no mappings for table {table}")
    ctypes = column_types(onto, table)
    checks = [c for col, (typ, prop) in ctypes.items() for c in _checks(f"e.`{col}`", typ, prop, f"{table}.{col}")]
    lines = [f"WITH e, [p IN [{', '.join(checks)}] WHERE p IS NOT NULL] AS problems"]

    def props_of(node_id: str) -> dict:
        return onto.nodes[node_id]["properties"]

    def ident(pairs: list[dict], node_id: str) -> list[tuple[str, str]]:
        return [(x["node_property"], _conv(f"e.`{x['relationship_column']}`",
                                           props_of(node_id)[x["node_property"]].get("type", "STRING"))) for x in pairs]

    # nodes this event writes, by (node id, identifying property -> column)
    own = {(m["node"], tuple(sorted((k, m["properties"][k]["column"]) for k in m["identifying_properties"])))
           for m in maps if m["type"] == "NODE"}
    first = maps[0]
    if first["type"] == "NODE":
        nprops = props_of(first["node"])
        keys = [(k, _conv(f"e.`{first['properties'][k]['column']}`", nprops[k].get("type", "STRING")))
                for k in first["identifying_properties"]]
        lines.append(f"OPTIONAL MATCH (old:`{onto.label(first['node'])}` {_map(keys)})")
    else:
        rel = onto.relationships[first["relationship"]]
        rprops = rel.get("properties", {})
        keys = [(k, _conv(f"e.`{first['properties'][k]['column']}`", rprops[k].get("type", "STRING")))
                for k in first["identifying_properties"]]
        lines.append(f"OPTIONAL MATCH ()-[old:`{rel['type']}` {_map(keys)}]->()")
    lines.append("WITH e, old IS NOT NULL AS existed, problems + CASE WHEN old IS NOT NULL AND old.run <> e.run "
                 "THEN ['CF_RUN_CLASH key belongs to run ' + old.run] ELSE [] END AS problems")
    # every relationship end not written by this same event must already exist
    for m in maps:
        if m["type"] != "RELATIONSHIP":
            continue
        rel = onto.relationships[m["relationship"]]
        cols = list(dict.fromkeys(x["relationship_column"] for x in m["from_node_identifier"] + m["to_node_identifier"]))
        present = " AND ".join(f"e.`{c}` IS NOT NULL" for c in cols)
        for side in ("from", "to"):
            nid = rel[side]["node"]
            sig = (nid, tuple(sorted((x["node_property"], x["relationship_column"]) for x in m[f"{side}_node_identifier"])))
            if sig in own:
                continue
            lines.append(f"OPTIONAL MATCH (x:`{onto.label(nid)}` {_map(ident(m[f'{side}_node_identifier'], nid))})")
            lines.append(f"WITH e, existed, problems + CASE WHEN {present} AND x IS NULL "
                         f"THEN ['CF_MISSING_ENDPOINT {m['id']} {side}'] ELSE [] END AS problems")
    writes = []
    for i, m in enumerate(maps):
        if m["type"] == "NODE":
            nid = m["node"]
            labels = [onto.label(nid), *onto.implied_labels(nid)]
            nprops = props_of(nid)
            keys = [(k, _conv(f"e.`{m['properties'][k]['column']}`", nprops[k].get("type", "STRING")))
                    for k in m["identifying_properties"]]
            rest = [(k, _conv(f"e.`{pm['column']}`", nprops[k].get("type", "STRING")))
                    for k, pm in m["properties"].items() if k not in m["identifying_properties"]]
            writes.append(f"  MERGE (n{i}:`{labels[0]}` {_map(keys)}) SET n{i} += {_map(rest)}"
                          + "".join(f" SET n{i}:`{lab}`" for lab in labels[1:]))
            writes.append("  WITH e")
        else:
            rel = onto.relationships[m["relationship"]]
            rprops = rel.get("properties", {})
            fn, tn = rel["from"]["node"], rel["to"]["node"]
            cols = list(dict.fromkeys(x["relationship_column"]
                                      for x in m["from_node_identifier"] + m["to_node_identifier"]))
            keys = [(k, _conv(f"e.`{m['properties'][k]['column']}`", rprops[k].get("type", "STRING")))
                    for k in m["identifying_properties"]]
            rest = [(k, _conv(f"e.`{pm['column']}`", rprops[k].get("type", "STRING")))
                    for k, pm in m["properties"].items() if k not in m["identifying_properties"]]
            writes += [
                "  CALL (e) {",
                "    WITH e WHERE " + " AND ".join(f"e.`{c}` IS NOT NULL" for c in cols),
                f"    MATCH (a:`{onto.label(fn)}` {_map(ident(m['from_node_identifier'], fn))})",
                f"    MATCH (b:`{onto.label(tn)}` {_map(ident(m['to_node_identifier'], tn))})",
                f"    MERGE (a)-[r:`{rel['type']}` {_map(keys)}]->(b) SET r += {_map(rest)}",
                "  }",
            ]
    while writes and writes[-1] == "  WITH e":
        writes.pop()
    lines += ["CALL (e, problems) {", "  WITH e WHERE size(problems) = 0", *writes, "}"]
    return lines


def table_statement(onto: Ontology, table: str) -> str:
    """Local form: one event bound as __value. Returns existed and problems; writes only when problems is empty."""
    return "\n".join(["WITH __value AS e", *_body(onto, table), "RETURN existed, problems"])


ISSUE_ID = ("'{topic}|' + coalesce(e.table, '?') + '|' + coalesce(e.tenant, '?') + '|' "
            "+ coalesce(toString(e.sourceId), '?') + '|v' + coalesce(toString(e.version), '?')")


def topic_statement(onto: Ontology, feed_id: str) -> str:
    """Kafka connector form for one feed's topic: dispatches on __value.table and parks problem events as SinkIssue
    nodes instead of failing, because a thrown error stops the connector task."""
    f = feeds()["feeds"][feed_id]
    topic, tables = f["topic"], list(f["tables"])
    park = [
        "  CALL (e, problems) {",
        "    WITH e, problems WHERE size(problems) > 0",
        f"    WITH e, problems, {ISSUE_ID} AS iid",
        "    MERGE (i:SinkIssue {tenant: '_platform', id: iid})",
        "      ON CREATE SET i.source = 'sink', i.sourceId = iid, i.version = 1, i.attempts = 0,",
        "                    i.effectiveFrom = datetime(), i.topic = '{topic}'",
        "    SET i.observedAt = datetime(), i.run = coalesce(e.run, 'unknown'), i.table = coalesce(e.table, '?'),",
        "        i.code = split(problems[0], ' ')[0], i.problems = problems, i.payload = apoc.convert.toJson(e),",
        ("        i.status = CASE WHEN all(p IN problems WHERE p STARTS WITH 'CF_MISSING_ENDPOINT') THEN 'retry' "
         "ELSE 'quarantined' END"),
        "  }",
    ]
    park += [
        "  CALL (e, problems) {",
        "    WITH e, problems WHERE size(problems) = 0",
        f"    WITH {ISSUE_ID} AS iid",
        "    MATCH (i:SinkIssue {tenant: '_platform', id: iid}) WHERE i.status = 'retry'",
        "    SET i.status = 'resolved', i.observedAt = datetime()",
        "  }",
    ]
    park = [ln.replace("{topic}", topic) for ln in park]
    parts = ["WITH __value AS ev"]
    for t in tables:
        body = ["  " + ln for ln in _body(onto, t)]
        parts += ["CALL (ev) {", f"  WITH ev AS e WHERE ev.table = {json.dumps(t)}", *body, *park, "}"]
    parts += ["CALL (ev) {", f"  WITH ev AS e WHERE NOT coalesce(ev.table, '') IN {json.dumps(tables)}",
              "  WITH e, ['CF_INVALID unknown table ' + coalesce(toString(e.table), 'null')] AS problems", *park, "}"]
    return "\n".join(parts)


def generated() -> dict:
    onto = Ontology.load().validate()
    f = feeds()
    return {
        "_comment": "Generated by `python -m graph.sink --write` from contracts/ontology and contracts/feeds.yaml. "
                    "Do not edit.",
        "ontologyVersion": onto.doc["version"],
        "tables": {t: {"feed": fid, "statement": table_statement(onto, t)} for t, fid in feed_tables().items()},
        "topics": {fd["topic"]: {"feed": fid, "statement": topic_statement(onto, fid)}
                   for fid, fd in f["feeds"].items()},
    }


# ---------- events ----------
def event_from_row(onto: Ontology, table: str, row: dict[str, str]) -> dict:
    """CSV row (strings) -> JSON event with typed scalars; datetimes stay ISO strings."""
    ctypes = column_types(onto, table)
    ev: dict = {"table": table}
    for col, val in row.items():
        typ, _ = ctypes.get(col, ("STRING", {}))
        v = convert(val, {"type": typ} if typ in ("INTEGER", "BOOLEAN") else {"type": "STRING"}, f"{table}.{col}")
        ev[col] = v
    return ev


def event_key(table: str, ev: dict) -> str:
    for f in feeds()["feeds"].values():
        if table in f["tables"]:
            return ":".join(str(ev.get(k)) for k in f["tables"][table]["key"])
    raise KeyError(table)


@dataclass
class Outcome:
    accepted: int = 0
    duplicate: int = 0
    rejected: list[dict] = field(default_factory=list)
    pending: list[dict] = field(default_factory=list)
    retried: int = 0

    def as_dict(self) -> dict:
        return {"accepted": self.accepted, "duplicate": self.duplicate, "rejected": len(self.rejected),
                "retried": self.retried, "pendingRetry": len(self.pending)}


def apply_events(session, events: list[dict], statements: dict[str, str], rounds: int = 3,
                 after=None) -> Outcome:
    """Apply events one transaction each, in order. Missing endpoints are retried after the pass, up to `rounds`
    passes; what remains is returned as pending (never dropped). Malformed events are rejected, never retried.
    `after(event, existed)` runs once per applied event (accepted or duplicate)."""
    out = Outcome()
    queue = list(events)
    for attempt in range(rounds):
        retry = []
        for ev in queue:
            stmt = statements.get(ev.get("table"))
            if stmt is None:
                out.rejected.append({"event": ev, "code": "CF_INVALID", "error": f"no feed table {ev.get('table')!r}"})
                continue
            try:
                row = session.execute_write(lambda tx, s=stmt, e=ev: tx.run(LOCAL_BIND + s, event=e).single().data())
            except Exception as err:  # only database constraint violations are a data outcome
                if "ConstraintValidation" not in type(err).__name__ + str(err):
                    raise
                out.rejected.append({"event": ev, "code": "CF_INVALID", "error": str(err)[:300]})
                continue
            problems = row["problems"]
            if problems:
                if all(p.startswith("CF_MISSING_ENDPOINT") for p in problems):
                    retry.append(ev)
                else:
                    code = next(p.split()[0] for p in problems if not p.startswith("CF_MISSING_ENDPOINT"))
                    out.rejected.append({"event": ev, "code": code, "error": "; ".join(problems)[:300]})
                continue
            existed = row["existed"]
            if attempt:
                out.retried += 1
            if existed:
                out.duplicate += 1
            else:
                out.accepted += 1
            if after is not None:
                after(ev, existed)
        queue = retry
        if not queue:
            break
    out.pending = [{"event": ev, "code": "CF_MISSING_ENDPOINT"} for ev in queue]
    return out


def main(argv: list[str]) -> int:
    if len(argv) == 1 and not argv[0].startswith("-"):
        print(table_statement(Ontology.load().validate(), argv[0]))
        return 0
    print("usage: python -m graph.sink <table>   (generate files with `python -m graph.contract --write`)")
    return 2


if __name__ == "__main__":
    import sys

    sys.exit(main(sys.argv[1:]))

__all__ = ["LoadError", "Outcome", "apply_events", "event_from_row", "event_key", "feed_tables", "feeds",
           "table_statement", "topic_statement"]
