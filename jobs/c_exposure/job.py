"""Architecture C batch job: group exposure for one portfolio, computed in Spark with decimal arithmetic.

Inputs
- The business definition of control (architecture G: the approved one as of the date, or the one named with
  --definition), the holdings snapshot and one approved group assignment per position, read by Spark through the
  Neo4j connector with the ontology's canonical tools (ontology_versions, exposure_snapshot,
  position_group_assignments): the tool queries run unchanged
  with bound parameters (lake.tool_read: the connector's script option carries the parameter map, apoc.cypher.run
  binds it).
- The customer's best hierarchy join, computed in Spark from the PostgreSQL ownership table read over JDBC: the current
  majority owner, one level deep (the same rule as adapters/T07_postgresql/hierarchy_join.sql).

Outputs
- A report with the same fields and values as services/exposure (the golden tests compare them).
- Explainable rows as Parquet and as an Iceberg table: positionId, groupId, snapshotId, graphVersion, pathIds,
  valueMinor and currency, plus status, the lake table snapshot the holdings came from and the as-of time.
- evidence/runs/<run>/c-exposure-<portfolio>-<asOf>.json with timings (compute cost per refresh).

Usage: uv run --extra spark python -m jobs.c_exposure.job --run demo42 --tenant N --portfolio FUND1 \\
         --as-of 2026-06-01T12:00:00Z [--snapshot H1] [--definition cf-control@2]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from decimal import Decimal
from pathlib import Path

from adapters.T07_postgresql.sync import pg_settings
from adapters.T24_iceberg import lake
from graph.connection import assert_run_id
from graph.ontology import Ontology
from services import definitions
from services.exposure.exposure import LIMIT_BPS, MAX_POSITIONS, UNRESOLVED, ExposureError

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "evidence/runs"
AS_OF = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def graph_version() -> str:
    doc = Ontology.load().doc
    return f"{doc['id']}@{doc['version']}"


def _schemas():
    from pyspark.sql.types import ArrayType, BooleanType, DecimalType, StringType, StructField, StructType

    s, arr = StringType(), ArrayType(StringType())
    snapshot = StructType([
        StructField("snapshotId", s), StructField("publishedAt", s), StructField("tableName", s),
        StructField("tableSnapshotId", s), StructField("latestSnapshotId", s), StructField("stale", BooleanType()),
        StructField("available", arr)])
    assignments = StructType([
        StructField("positionId", s, False), StructField("securityId", s), StructField("issuerId", s),
        StructField("valueMinor", DecimalType(38, 0), False), StructField("currency", s), StructField("status", s),
        StructField("groupId", s), StructField("candidateGroupIds", arr), StructField("groupPaths", ArrayType(arr)),
        StructField("groupHopIds", ArrayType(arr)), StructField("disputedGroupId", s),
        StructField("disputedPaths", ArrayType(arr)), StructField("disputedHopIds", ArrayType(arr)),
        StructField("evidenceIds", arr)])
    return snapshot, assignments


def definitions_schema():
    from pyspark.sql.types import LongType, StringType, StructField, StructType

    s = StringType()
    return StructType([StructField(k, s) for k in ("definitionId", "ontologyId", "version", "status", "approvedBy",
                                                   "proposedBy", "summary", "controlRule")]
                      + [StructField("thresholdBps", LongType())]
                      + [StructField(k, s) for k in ("controlExpression", "contentHash")])


def read_definition(spark, tenant: str, as_of: str, requested: str | None = None) -> dict:
    """The business definition the job computes with, read through the connector and chosen as services do."""
    rows = [r.asDict() for r in lake.tool_read(spark, "ontology_versions", definitions_schema(), tenant=tenant,
                                                ontologyId=definitions.ONTOLOGY_ID, asOf=as_of).collect()]
    try:
        return definitions.choose(rows, as_of, requested)
    except definitions.DefinitionError as e:
        raise ExposureError(e.code, str(e)) from e


def read_inputs(spark, tenant: str, portfolio: str, as_of: str, snapshot: str,
                definition: dict) -> tuple[dict, object]:
    """The snapshot (one row, as a dict) and the assignments (a DataFrame), both read through the connector."""
    snap_schema, rows_schema = _schemas()
    first = lake.tool_read(spark, "exposure_snapshot", snap_schema, tenant=tenant, portfolioId=portfolio,
                           asOf=as_of, snapshotId=snapshot).first()
    if first is None:  # the tool always returns one row; none means the read itself went wrong
        raise RuntimeError("exposure_snapshot returned no row through the connector")
    snap = first.asDict(recursive=True)
    if snap["snapshotId"] is None:
        raise ExposureError("no_snapshot", f"no valued holdings snapshot published by {as_of} for {portfolio}")
    rows = lake.tool_read(spark, "position_group_assignments", rows_schema, tenant=tenant, portfolioId=portfolio,
                          snapshotId=snap["snapshotId"], asOf=as_of, definitionId=definition["definitionId"],
                          limit=MAX_POSITIONS + 1).cache()
    if rows.count() > MAX_POSITIONS:
        raise ExposureError("too_many_positions", f"more than {MAX_POSITIONS} positions")
    return snap, rows


def hierarchy_parents_df(spark, tenant: str, as_of: str):
    """The customer's hierarchy join in Spark: per owned party, the current version of each link as of as_of (latest
    observed by then, effective then), stake above 5000 bps, largest stake wins, ties to the smaller owner ID."""
    from pyspark.sql import Window
    from pyspark.sql import functions as F

    pg = pg_settings()
    src = (spark.read.format("jdbc")
           .option("url", f"jdbc:postgresql://{pg['host']}:{pg['port']}/{pg['dbname']}")
           .option("driver", "org.postgresql.Driver").option("dbtable", "ownership")
           .option("user", pg["user"]).option("password", pg["password"])
           .load().where(F.col("tenant") == tenant))
    t = F.to_timestamp(F.lit(as_of))
    latest = (src.where(F.col("observed_at") <= t)
              .withColumn("owner", F.trim("owner_id")).withColumn("owned", F.trim("owned_id"))
              .withColumn("rk", F.row_number().over(Window.partitionBy("owner", "owned").orderBy(F.desc("version"))))
              .where(F.col("rk") == 1))
    live = latest.where((F.col("effective_from") <= t)
                        & (F.col("effective_to").isNull() | (F.col("effective_to") > t))
                        & (F.col("stake_bps") > 5000))
    pick = Window.partitionBy("owned").orderBy(F.desc("stake_bps"), F.asc("owner"))
    return (live.withColumn("rk", F.row_number().over(pick)).where(F.col("rk") == 1)
            .select(F.col("owned").alias("issuerId"), F.col("owner").alias("parentId")))


def compute(spark, snap: dict, df, tenant: str, portfolio: str, as_of: str,
            limit_bps: int = LIMIT_BPS) -> tuple[dict, object]:
    from pyspark.sql import functions as F

    n = df.count()
    if df.select("positionId").distinct().count() != n:
        raise ExposureError("duplicate_position", "a position appears more than once in the assignments")
    currencies = sorted(r["currency"] for r in df.select("currency").distinct().collect())
    if len(currencies) > 1:
        raise ExposureError("mixed_currency", f"positions in {currencies}: no dated FX rate is applied here")
    total = df.agg(F.sum("valueMinor").alias("t")).first()["t"] or Decimal(0)
    tot = F.lit(total).cast("decimal(38,0)")

    def measured(frame, key):
        v = F.col("valueMinor")
        return (frame.withColumn("bps", F.when(tot == 0, F.lit(0)).otherwise(
                    F.floor((v * 20000 + tot) / (tot * 2))).cast("long"))
                .withColumn("breached", (tot > 0) & (v * 10000 > tot * limit_bps))
                .orderBy(F.desc("valueMinor"), F.col(key).isNull(), F.col(key)))

    unresolved = F.col("status").isin(*UNRESOLVED)
    direct = measured(df.groupBy("issuerId").agg(F.sum("valueMinor").alias("valueMinor")), "issuerId")
    groups = measured(
        df.where(~unresolved).groupBy("groupId").agg(
            F.sum("valueMinor").alias("valueMinor"),
            F.array_sort(F.array_distinct(F.flatten(F.flatten(F.collect_list("groupPaths"))))).alias("members"),
            F.array_sort(F.collect_list("positionId")).alias("positionIds")), "groupId")
    disputed = measured(
        df.where(F.col("disputedGroupId").isNotNull()).groupBy(F.col("disputedGroupId").alias("groupId")).agg(
            F.sum("valueMinor").alias("valueMinor"),
            F.array_sort(F.collect_list("positionId")).alias("positionIds"),
            F.array_sort(F.array_distinct(F.flatten(F.flatten(F.collect_list("disputedHopIds"))))).alias("hopIds")),
        "groupId")
    unknown_minor = df.where(unresolved).agg(F.sum("valueMinor").alias("u")).first()["u"] or Decimal(0)
    parents = hierarchy_parents_df(spark, tenant, as_of)
    hj = measured(df.join(parents, "issuerId", "left")
                  .withColumn("groupId", F.when(F.col("issuerId").isNull(), F.lit(None))
                              .otherwise(F.coalesce("parentId", "issuerId")))
                  .groupBy("groupId").agg(F.sum("valueMinor").alias("valueMinor")), "groupId")

    def rows_of(frame, key, extra=()):
        return [{key: r[key], "valueMinor": int(r["valueMinor"]), "bps": r["bps"], "breached": r["breached"],
                 **{e: list(r[e]) for e in extra}} for r in frame.collect()]

    group_rows = rows_of(groups, "groupId", ("members", "positionIds"))
    assigned = sum(g["valueMinor"] for g in group_rows)
    unknown_minor = int(unknown_minor)
    total = int(total)
    report = {
        "portfolioId": portfolio, "asOf": as_of, "snapshot": snap, "stale": snap["stale"],
        "currency": currencies[0] if currencies else None, "totalMinor": total, "limitBps": limit_bps,
        "direct": rows_of(direct, "issuerId"),
        "groups": group_rows,
        "disputed": rows_of(disputed, "groupId", ("positionIds", "hopIds")),
        "unknown": {"valueMinor": unknown_minor,
                    "bps": 0 if total == 0 else (2 * unknown_minor * 10000 + total) // (2 * total)},
        "review": sorted(r["positionId"] for r in df.where(F.col("status") == "conflict").collect()),
        "breaches": sorted(g["groupId"] for g in group_rows if g["breached"]),
        "reconciliation": {"positions": n, "positionsMinor": total, "assignedMinor": assigned,
                           "unknownMinor": unknown_minor, "balanced": assigned + unknown_minor == total},
        "hierarchyJoin": rows_of(hj, "groupId"),
    }
    export = df.select(
        "positionId", "groupId", F.lit(snap["snapshotId"]).alias("snapshotId"),
        F.lit(snap["tableName"]).cast("string").alias("tableName"),
        F.lit(snap["tableSnapshotId"]).cast("string").alias("tableSnapshotId"),
        F.lit(graph_version()).alias("graphVersion"),
        F.transform("groupHopIds", lambda hops: F.array_join(hops, ">")).alias("pathIds"),
        F.col("valueMinor").cast("long").alias("valueMinor"), "currency", "status", "disputedGroupId",
        F.lit(tenant).alias("tenant"), F.lit(portfolio).alias("portfolioId"), F.lit(as_of).alias("asOf"))
    return report, export


def write_export(spark, run: str, portfolio: str, as_of: str, export) -> dict:
    from pyspark.sql import functions as F

    stamp = as_of.replace("-", "").replace(":", "")
    path = ROOT / "seed/out" / run / "lake/exports/c_exposure" / f"portfolio={portfolio}" / f"asOf={stamp}"
    export.coalesce(1).write.mode("overwrite").parquet(str(path))
    table = f"lake.{lake.namespace(run)}.c_exposure_rows"
    rows = export.withColumn("run", F.lit(run))
    if spark.catalog.tableExists(table):
        rows.writeTo(table).append()
    else:
        rows.writeTo(table).create()
    snap = spark.sql(f"SELECT snapshot_id FROM {table}.snapshots ORDER BY committed_at DESC LIMIT 1").first()
    return {"parquet": str(path.relative_to(ROOT)), "table": table, "tableSnapshotId": str(snap["snapshot_id"])}


def run_job(run: str, tenant: str, portfolio: str, as_of: str, snapshot: str = "", spark=None,
            definition: str | None = None) -> dict:
    assert_run_id(run)
    if not AS_OF.match(as_of):
        raise ValueError("as_of must be UTC ISO 8601 like 2026-06-01T12:00:00Z")
    own = spark is None
    spark = spark or lake.spark_session("cf-c-exposure")
    try:
        t0 = time.perf_counter()
        d = read_definition(spark, tenant, as_of, definition)
        snap, rows = read_inputs(spark, tenant, portfolio, as_of, snapshot, d)
        t1 = time.perf_counter()
        report, export = compute(spark, snap, rows, tenant, portfolio, as_of)
        report["definition"] = definitions.stated(d)
        report["export"] = write_export(spark, run, portfolio, as_of, export)
        t2 = time.perf_counter()
    finally:
        if own:
            spark.stop()
    report["graphVersion"] = graph_version()
    report["timings"] = {"graphReadSeconds": round(t1 - t0, 2), "sparkSeconds": round(t2 - t1, 2),
                         "conditions": "local[2] Spark on one laptop; graph read through the Neo4j connector; JVM start and package resolution excluded"}
    report["versions"] = lake.VERSIONS
    stamp = as_of.replace("-", "").replace(":", "")
    (EVIDENCE / run).mkdir(parents=True, exist_ok=True)
    (EVIDENCE / run / f"c-exposure-{portfolio}-{stamp}.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--tenant", default="N")
    ap.add_argument("--portfolio", default="FUND1")
    ap.add_argument("--as-of", default="2026-06-01T12:00:00Z")
    ap.add_argument("--snapshot", default="")
    ap.add_argument("--definition", default=None, help="a loaded business definition, e.g. cf-control@2")
    a = ap.parse_args(argv)
    rep = run_job(a.run, a.tenant, a.portfolio, a.as_of, a.snapshot, definition=a.definition)
    print(json.dumps({k: rep[k] for k in ("definition", "totalMinor", "groups", "unknown", "breaches", "hierarchyJoin", "export",
                                          "timings")}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
