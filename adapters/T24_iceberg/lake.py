"""Architecture C flagship path (T24 Iceberg, T25 Parquet, T08 Spark): holdings into the lake, then into the graph.

1. publish: the run's holdings tables are written as Parquet files, then registered as Iceberg tables in a local
   Hadoop catalog (`lake`, warehouse under seed/out/lake). Each table's actual Iceberg snapshot ID is recorded.
2. load:    each table is read back pinned to that snapshot ID and written to Neo4j by the Spark connector, nodes first
   (portfolios, snapshots, securities), then positions with their links. Every row runs the generated statement for the
   holdings feed (graph/generated/sink.json topic holdings.v1): the same Cypher as the local path and the Kafka sink.
   Rows with data problems are parked as SinkIssue nodes, never dropped and never failing the job. Snapshot nodes carry
   the Iceberg table name and snapshot ID, so a result can name exactly what it read.
3. reconcile: rows written per table against what the connector reads back from the graph (label reads with pushed-down
   run filters) and against parked rows.

Writes that touch the same node are kept in one partition (securities by issuer, positions by portfolio), and the
connector retries a failed batch; the statements are idempotent MERGEs on constrained keys, so a retry cannot duplicate.

Governed reads for Spark jobs (tool_read): the ontology's canonical read tools run through the connector unchanged,
with their parameters bound (script + apoc.cypher.run), so jobs read the graph in Spark rather than through a driver.

Usage: uv run --extra spark python -m adapters.T24_iceberg.lake --run demo42
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from adapters.T24_iceberg import holdings
from graph.connection import assert_local_write_target, assert_run_id, driver, settings
from graph.ontology import Ontology
from graph.sink import column_types
from graph.tools import check_params, run_tool

ROOT = Path(__file__).resolve().parents[2]
WAREHOUSE = ROOT / "seed/out/lake/warehouse"
IVY_CACHE = ROOT / ".cache/ivy"
EVIDENCE = ROOT / "evidence/runs"
VERSIONS = {"spark": "4.1.4", "scala": "2.13", "iceberg": "1.12.0", "neo4jConnector": "6.1.2-s_2.13",
            "postgresJdbc": "42.7.15"}
PACKAGES = [
    f"org.apache.iceberg:iceberg-spark-runtime-4.1_{VERSIONS['scala']}:{VERSIONS['iceberg']}",
    f"org.neo4j.connectors:spark:{VERSIONS['neo4jConnector']}",
    f"org.postgresql:postgresql:{VERSIONS['postgresJdbc']}",
]
NEO4J = "org.neo4j.spark.DataSource"
LABELS = {"portfolios": "Portfolio", "snapshots": "Snapshot", "securities": "Security", "positions": "Position"}
PARTITION_BY = {"securities": ["tenant", "issuerId"], "positions": ["tenant", "portfolioId"]}


def spark_session(app: str = "cf-c"):
    import os

    from pyspark.sql import SparkSession

    WAREHOUSE.mkdir(parents=True, exist_ok=True)
    IVY_CACHE.mkdir(parents=True, exist_ok=True)
    # deploy/lake/ivysettings.xml reads the cache directory from this JVM property
    os.environ["JDK_JAVA_OPTIONS"] = f"-Dcf.ivy.cache={IVY_CACHE}"
    return (SparkSession.builder.master("local[2]").appName(app)
            .config("spark.jars.packages", ",".join(PACKAGES))
            .config("spark.jars.ivySettings", str(ROOT / "deploy/lake/ivysettings.xml"))
            .config("spark.sql.extensions", "org.apache.iceberg.spark.extensions.IcebergSparkSessionExtensions")
            .config("spark.sql.catalog.lake", "org.apache.iceberg.spark.SparkCatalog")
            .config("spark.sql.catalog.lake.type", "hadoop")
            .config("spark.sql.catalog.lake.warehouse", str(WAREHOUSE))
            .config("spark.sql.session.timeZone", "UTC")
            .config("spark.sql.shuffle.partitions", "4")
            .config("spark.ui.enabled", "false")
            .config("spark.driver.bindAddress", "127.0.0.1")
            .config("spark.driver.host", "127.0.0.1")
            .getOrCreate())


def namespace(run: str) -> str:
    return "run_" + run.replace("-", "_")


def neo4j_options() -> dict[str, str]:
    """Local Neo4j only (graph.connection refuses other hosts for writes)."""
    s = settings()
    assert_local_write_target(s["uri"], s["database"])
    return {"url": s["uri"], "database": s["database"], "authentication.type": "basic",
            "authentication.basic.username": s["user"], "authentication.basic.password": s["password"]}


def schema_for(table: str):
    """Spark schema from the ontology's column types: integers as 64-bit, booleans, everything else strings
    (identifiers keep leading zeros; datetimes stay ISO 8601 strings, converted by the statement)."""
    from pyspark.sql.types import BooleanType, LongType, StringType, StructField, StructType

    onto = Ontology.load().validate()
    spark_type = {"INTEGER": LongType(), "BOOLEAN": BooleanType()}
    cols = [c["name"] for c in onto.tables[table]["columns"]]
    types = column_types(onto, table)
    return StructType([StructField(c, spark_type.get(types.get(c, ("STRING", {}))[0], StringType()), True)
                       for c in cols])


def connector_query(statement: str) -> str:
    """The connector parses and re-renders write queries (it wraps them in UNWIND $events AS event), which does not
    preserve every construct the generated statements use. As in the Kafka connector, the statement runs unchanged
    inside apoc.cypher.doIt with the row bound as __value; it is passed as an escaped string literal because the
    connector's write query takes no parameter map of ours."""
    literal = statement.replace("\\", "\\\\").replace("'", "\\'")
    return f"CALL apoc.cypher.doIt('{literal}', {{__value: event}}) YIELD value FINISH"


def cypher_literal(v) -> str:
    """A checked parameter value as a Cypher literal (strings escaped like connector_query; integers and booleans as
    written). Only these types reach a script: the tools' parameters are checked against their declared types first."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return "'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'"
    raise TypeError(f"no Cypher literal for {type(v).__name__}")


def tool_read(spark, tool_id: str, schema, **params):
    """Run a canonical read tool through the connector, its query unchanged and its parameters bound.

    The connector's `query` option takes no parameter map. Its `script` option runs first and its result reaches the
    read query as scriptResult, so the script returns the checked parameter map, and the tool's query runs inside
    apoc.cypher.run with that map as real parameters. The tool text travels as a string literal, which the connector
    does not parse. Each row comes back as one JSON string parsed against `schema`, so the column types never depend
    on the connector's sampling (all-null or empty columns stay typed). The connector samples the query for a schema
    before the script's result exists; the IS NOT NULL guard makes that sample empty instead of a parameter error,
    and the empty sample yields the single string column `json`. One partition and no retries: a partitioned
    read pages through SKIP/LIMIT windows of an unordered result, and a retried read can repeat rows."""
    from pyspark.sql import functions as F

    tool = check_params(tool_id, params)
    if tool["type"] != "CANONICAL_READ_QUERY":
        raise ValueError(f"{tool_id} is not a read tool")
    script = "RETURN {" + ", ".join(f"`{k}`: {cypher_literal(v)}" for k, v in sorted(params.items())) + "} AS params"
    literal = tool["query"].replace("\\", "\\\\").replace("'", "\\'")
    query = (f"WITH scriptResult[0].params AS params WHERE params IS NOT NULL "
             f"CALL apoc.cypher.run('{literal}', params) YIELD value "
             "RETURN apoc.convert.toJson(value) AS json")
    raw = (spark.read.format(NEO4J).options(**neo4j_options()).option("script", script).option("query", query)
           .option("partitions", "1").option("transaction.retries", "0").load())
    return raw.select(F.from_json("json", schema, {"mode": "FAILFAST"}).alias("r")).select("r.*")


def publish(spark, run: str) -> dict:
    """Write each holdings table as Parquet, register it as an Iceberg table and record its snapshot ID."""
    ns = namespace(run)
    raw = ROOT / "seed/out" / run / "lake/raw"
    spark.sql(f"CREATE NAMESPACE IF NOT EXISTS lake.{ns}")
    events = holdings.run_events(run)
    out = {}
    for t in holdings.tables():
        schema = schema_for(t)
        rows = [{c: e.get(c) for c in schema.fieldNames()} for e in events if e["table"] == t]
        df = spark.createDataFrame(rows, schema)
        df.write.mode("overwrite").parquet(str(raw / t))
        spark.read.schema(schema).parquet(str(raw / t)).writeTo(f"lake.{ns}.{t}").createOrReplace()
        snap = spark.sql(f"SELECT snapshot_id FROM lake.{ns}.{t}.snapshots ORDER BY committed_at DESC LIMIT 1").first()
        out[t] = {"table": f"lake.{ns}.{t}", "snapshotId": str(snap["snapshot_id"]), "rows": len(rows),
                  "parquet": str((raw / t).relative_to(ROOT))}
    return out


def pinned(spark, entry: dict):
    return spark.read.option("versionAsOf", entry["snapshotId"]).table(entry["table"])


def load(spark, run: str, tables: dict) -> dict:
    """Read each table pinned to its Iceberg snapshot and write it through the connector."""
    from pyspark.sql import functions as F

    gen = json.loads((ROOT / "graph/generated/sink.json").read_text())
    topic = holdings.feeds()["feeds"][holdings.FEED]["topic"]
    statement = connector_query(gen["topics"][topic]["statement"])
    opts = neo4j_options()
    pos = tables["positions"]
    written = {}
    for t in holdings.tables():
        df = pinned(spark, tables[t]).withColumn("table", F.lit(t))
        if t == "snapshots":  # the graph records which lake table snapshot the holdings were read from
            df = (df.withColumn("tableName", F.lit(pos["table"]))
                    .withColumn("tableSnapshotId", F.lit(pos["snapshotId"])))
        df = df.repartition(*PARTITION_BY[t]) if t in PARTITION_BY else df.coalesce(1)
        (df.write.format(NEO4J).mode("Append").options(**opts)
           .option("query", statement).option("batch.size", "500")
           .option("transaction.retries", "3").option("transaction.retry.timeout", "200")
           .save())
        written[t] = df.count()
    return written


def reconcile(spark, run: str, written: dict) -> dict:
    """What the graph holds for this run, read back through the connector, and what was parked."""
    from pyspark.sql import functions as F

    opts = neo4j_options()
    counts = {}
    for t, label in LABELS.items():
        df = spark.read.format(NEO4J).options(**opts).option("labels", f":{label}").load()
        counts[t] = df.where(F.col("run") == run).count()
    drv, db = driver()
    topic = holdings.feeds()["feeds"][holdings.FEED]["topic"]
    with drv, drv.session(database=db) as s:
        parked = {st: [i["issueId"] for i in run_tool(s, "sink_issues", status=st, limit=1000)
                       if i["run"] == run and i["topic"] == topic] for st in ("retry", "quarantined")}
    return {"graphCounts": counts, "parked": parked,
            "balanced": all(counts[t] + sum(1 for st in parked.values() for i in st if f"|{t}|" in i) == written[t]
                            for t in written)}


def publish_and_load(run: str, spark=None) -> dict:
    assert_run_id(run)
    t0 = time.perf_counter()
    own = spark is None
    spark = spark or spark_session()
    try:
        tables = publish(spark, run)
        written = load(spark, run, tables)
        rec = reconcile(spark, run, written)
    finally:
        if own:
            spark.stop()
    rep = {"run": run, "versions": VERSIONS, "tables": tables,
           "icebergSnapshots": {t: v["snapshotId"] for t, v in tables.items()},
           "written": written, **rec, "seconds": round(time.perf_counter() - t0, 1)}
    (EVIDENCE / run).mkdir(parents=True, exist_ok=True)
    (EVIDENCE / run / "c-lake.json").write_text(json.dumps(rep, indent=2) + "\n")
    return rep


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="demo42")
    a = ap.parse_args(argv)
    print(json.dumps(publish_and_load(a.run), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
