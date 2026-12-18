"""Architecture G: the Ossie group exposure metric computed outside Neo4j, through one open-source Ossie converter.

The semantic model of each definition (contracts/ossie/cf-holdings.v*.semantic_model.yaml) goes through the dbt
MetricFlow converter of apache/ossie-converters (pinned: contracts/ossie/README.md) into a MetricFlow semantic manifest.
MetricFlow writes the PostgreSQL for group_exposure_minor by issuer_id__group_id and for portfolio_value_minor; the
SQL runs over rows staged from the same sources the graph was built from (the seed run's holdings files and the architecture
B system of record), inside one PostgreSQL transaction that is rolled back. Neo4j is not read for the figure; it is
read afterwards, separately, to compare (the canonical tool group_exposure under the same definition).

Every converter issue is reported as an exclusion (a lossy conversion), as are the parts of the graph answer the
metric does not have (disputed weight, review status).

Usage: uv run --extra ossie python -m adapters.T82_ossie.metric --run demo42 --as-of 2026-06-03T00:00:00Z \\
         [--tenant N] [--portfolio FUND1] [--version 1|2|all] [--no-graph]
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from pathlib import Path

import psycopg

from adapters.T07_postgresql import sync
from adapters.T82_ossie import bridge, documents, rules
from graph.connection import assert_run_id

ROOT = documents.ROOT
SQL = ROOT / "contracts/sql/g_semantic.sql"
SEED_OUT = ROOT / "seed/out"
EVIDENCE = ROOT / "evidence/runs"
AS_OF = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
GROUP_METRIC, TOTAL_METRIC, GROUP_BY = "group_exposure_minor", "portfolio_value_minor", "issuer_id__group_id"
NOT_IN_METRIC = [
    {"element": "disputed weight", "reason": "the graph flags value whose control was withdrawn by a correction as "
               "disputed (architecture C); the metric assigns each position to the group its definition gives and has no "
               "disputed state"},
    {"element": "review status", "reason": "positions the graph sends to review (conflicting groups, circular or "
               "truncated paths) appear in the metric with a null group_id, value kept in the denominator"},
]


def bps(value: int, total: int) -> int:
    return 0 if total == 0 else (2 * value * 10000 + total) // (2 * total)


# ---------- Ossie -> MetricFlow ----------
def convert(v: documents.Version):
    """The MetricFlow manifest for one definition, and the converter's issues (each a lossy conversion)."""
    from ossie import OssieSemanticModel
    from ossie_dbt import OssieToMSIConverter

    model = OssieSemanticModel.from_ossie_yaml(documents.path(v.version, "semantic_model").read_text())
    res = OssieToMSIConverter().convert(model)
    return res.output, [str(i) for i in res.issues]


class _Explain:
    """The minimal SQL client MetricFlow needs to render PostgreSQL; it never connects (explain only)."""

    def __init__(self):
        from metricflow.protocols.sql_client import SqlEngine
        from metricflow.sql.render.postgres import PostgresSQLSqlPlanRenderer

        self.sql_engine_type = SqlEngine.POSTGRES
        self.sql_plan_renderer = PostgresSQLSqlPlanRenderer()

    def render_bind_parameter_key(self, key: str) -> str:
        return "%(" + key + ")s"

    def close(self) -> None:
        pass


def metric_sql(manifest) -> dict[str, str]:
    from metricflow.engine.metricflow_engine import MetricFlowEngine, MetricFlowQueryRequest
    from metricflow_semantics.model.semantic_manifest_lookup import SemanticManifestLookup

    eng = MetricFlowEngine(SemanticManifestLookup(manifest), _Explain())
    out = {}
    for metric, group_by in ((GROUP_METRIC, [GROUP_BY]), (TOTAL_METRIC, [])):
        stmt = eng.explain(MetricFlowQueryRequest.create(metric_names=[metric], group_by_names=group_by)).sql_statement
        if stmt.bind_parameter_set.param_dict:
            raise ValueError(f"MetricFlow SQL for {metric} has bind parameters; expected none")
        out[metric] = stmt.sql
    return out


# ---------- staging ----------
def _latest(path: Path, as_of: str, tenant: str) -> dict[str, dict]:
    """The latest version of each row observed by as_of, by id."""
    out: dict[str, dict] = {}
    with path.open(newline="") as f:
        for r in csv.DictReader(f):
            if r["tenant"] != tenant or r["observedAt"] > as_of:
                continue
            if r["id"] not in out or int(r["version"]) > int(out[r["id"]]["version"]):
                out[r["id"]] = r
    return out


def holdings(run: str, tenant: str, portfolio: str, as_of: str, snapshot: str = "") -> tuple[str, list[dict]]:
    """The positions of one portfolio snapshot as known at as_of: the named snapshot, else the latest published by
    as_of that holds the portfolio (a tie is an error, not a guess)."""
    d = SEED_OUT / run
    snaps = _latest(d / "snapshots.csv", as_of, tenant)
    secs = _latest(d / "securities.csv", as_of, tenant)
    pos = [p for p in _latest(d / "positions.csv", as_of, tenant).values()
           if p["portfolioId"] == portfolio and p["marketValueMinor"] not in ("", None)]
    if not snapshot:
        held = {p["snapshotId"] for p in pos if p["snapshotId"] in snaps and snaps[p["snapshotId"]]["publishedAt"] <= as_of}
        if not held:
            raise ValueError(f"no snapshot of {portfolio} published by {as_of}")
        last = max(snaps[s]["publishedAt"] for s in held)
        latest = sorted(s for s in held if snaps[s]["publishedAt"] == last)
        if len(latest) != 1:
            raise ValueError(f"snapshots {latest} of {portfolio} share the latest publication time; name one")
        snapshot = latest[0]
    rows = []
    for p in sorted((p for p in pos if p["snapshotId"] == snapshot), key=lambda p: p["id"]):
        sec = secs.get(p["securityId"])
        rows.append({"tenant": p["tenant"], "source": p["source"], "source_id": p["sourceId"],
                     "record_version": int(p["version"]), "position_id": p["id"], "portfolio_id": p["portfolioId"],
                     "security_id": p["securityId"], "issuer_id": (sec or {}).get("issuerId") or None,
                     "snapshot_id": snapshot, "market_value_minor": int(p["marketValueMinor"]),
                     "currency": p["currency"], "published_at": snaps[snapshot]["publishedAt"][:10]})
    return snapshot, rows


OWNERSHIP_ASOF = """
INSERT INTO g_semantic.ownership_asof
SELECT o.tenant, o.source, trim(o.owner_id) || '-' || trim(o.owned_id), o.version, trim(o.owner_id),
       trim(o.owned_id), o.stake_bps, o.verified_control, o.doc_id
FROM public.ownership o
WHERE o.tenant = %(tenant)s AND o.run = %(run)s AND o.observed_at <= %(as_of)s
  AND o.version = (SELECT max(x.version) FROM public.ownership x
                   WHERE x.tenant = o.tenant AND x.run = o.run AND x.owner_id = o.owner_id
                     AND x.owned_id = o.owned_id AND x.observed_at <= %(as_of)s)
  AND o.effective_from <= %(as_of)s AND (o.effective_to IS NULL OR o.effective_to > %(as_of)s)"""


def stage(conn: psycopg.Connection, run: str, tenant: str, as_of: str, rows: list[dict],
          versions: list[documents.Version]) -> dict:
    conn.execute(SQL.read_text())
    cols = list(rows[0]) if rows else []
    with conn.cursor() as cur:
        for r in rows:
            cur.execute(f"INSERT INTO g_semantic.positions ({', '.join(cols)}) VALUES "
                        f"({', '.join('%(' + c + ')s' for c in cols)})", r)
        cur.execute(OWNERSHIP_ASOF, {"tenant": tenant, "run": run, "as_of": as_of})
        links = cur.rowcount
        cur.execute("INSERT INTO g_semantic.time_spine VALUES (%s::date)", (as_of[:10],))
    for v in versions:
        rule = rules.from_version(v)
        conn.execute(bridge.issuer_group_view(rule, v.dataset("issuer_groups")["source"].split(".", 1)[1]))
    return {"positions": len(rows), "ownershipLinks": links}


def run_metric(conn: psycopg.Connection, sql: dict[str, str]) -> tuple[dict, int]:
    groups = {}
    for r in conn.execute(sql[GROUP_METRIC]).fetchall():
        groups[r[0]] = int(r[1] or 0)
    [total] = conn.execute(sql[TOTAL_METRIC]).fetchone()
    return groups, int(total or 0)


# ---------- graph, for comparison only ----------
def graph_groups(tenant: str, portfolio: str, snapshot: str, as_of: str, definition_id: str) -> tuple[dict, int]:
    from graph.connection import driver
    from graph.tools import run_tool

    drv, db = driver()[:2]
    with drv, drv.session(database=db) as s:
        rows = run_tool(s, "group_exposure", tenant=tenant, portfolioId=portfolio, snapshotId=snapshot, asOf=as_of,
                        definitionId=definition_id)
    return {r["groupId"]: r["groupMinor"] for r in rows}, (rows[0]["totalMinor"] if rows else 0)


def shaped(groups: dict, total: int) -> list[dict]:
    return [{"groupId": g, "valueMinor": v, "bps": bps(v, total)}
            for g, v in sorted(groups.items(), key=lambda kv: (-kv[1], kv[0] is None, kv[0] or ""))]


def compute(run: str, as_of: str, tenant: str = "N", portfolio: str = "FUND1", versions: list[str] | None = None,
            snapshot: str = "", graph: bool = True) -> dict:
    assert_run_id(run)
    if not AS_OF.match(as_of):
        raise ValueError("as_of must be UTC ISO 8601 like 2026-06-03T00:00:00Z")
    every = documents.all_versions()
    vs = [every[x] for x in (versions or sorted(every))]
    snapshot, rows = holdings(run, tenant, portfolio, as_of, snapshot)
    t0 = time.perf_counter()
    converted = {v.version: convert(v) for v in vs}
    sql = {ver: metric_sql(m) for ver, (m, _) in converted.items()}
    t1 = time.perf_counter()
    results = {}
    with sync.connect(write=True) as conn, conn.transaction(force_rollback=True):
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('cf.g_semantic'))")
        staged = stage(conn, run, tenant, as_of, rows, vs)
        for v in vs:
            groups, total = run_metric(conn, sql[v.version])
            results[v.version] = {"groups": groups, "total": total}
    t2 = time.perf_counter()
    out = {"run": run, "tenant": tenant, "portfolioId": portfolio, "snapshotId": snapshot, "asOf": as_of,
           "converter": documents.PIN, "staged": staged, "versions": {}}
    for v in vs:
        r = results[v.version]
        rec = {"definitionId": v.definition_id, "contentHash": v.content_hash,
               "controlRule": rules.from_version(v).rule, "totalMinor": r["total"],
               "groups": shaped(r["groups"], r["total"]), "sql": sql[v.version],
               "exclusions": [{"element": "converter", "reason": i} for i in converted[v.version][1]]
               + NOT_IN_METRIC}
        if graph:
            g, gt = graph_groups(tenant, portfolio, snapshot, as_of, v.definition_id)
            rec["graph"] = {"tool": "group_exposure", "totalMinor": gt, "groups": shaped(g, gt)}
            rec["matchesGraph"] = rec["graph"]["groups"] == rec["groups"] and gt == r["total"]
        out["versions"][v.version] = rec
    out["timings"] = {"convertSeconds": round(t1 - t0, 2), "stageAndQuerySeconds": round(t2 - t1, 2)}
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--tenant", default="N")
    ap.add_argument("--portfolio", default="FUND1")
    ap.add_argument("--as-of", default="2026-06-03T00:00:00Z")
    ap.add_argument("--snapshot", default="")
    ap.add_argument("--version", default="all", help="1, 2 or all")
    ap.add_argument("--no-graph", action="store_true", help="skip the comparison with the graph")
    a = ap.parse_args(argv)
    rep = compute(a.run, a.as_of, a.tenant, a.portfolio, None if a.version == "all" else [a.version], a.snapshot,
                  graph=not a.no_graph)
    stamp = a.as_of.replace("-", "").replace(":", "")
    (EVIDENCE / a.run).mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / a.run / f"g-metric-{a.portfolio}-{stamp}.json"
    path.write_text(json.dumps(rep, indent=2) + "\n")
    for r in rep["versions"].values():
        print(f"{r['definitionId']}: " + ", ".join(f"{g['groupId']} {g['bps'] / 100:g}%" for g in r["groups"])
              + (f"; graph {'matches' if r['matchesGraph'] else 'DIFFERS'}" if "matchesGraph" in r else ""))
    print(f"evidence: {path.relative_to(ROOT)}")
    return 0 if all(r.get("matchesGraph", True) for r in rep["versions"].values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
