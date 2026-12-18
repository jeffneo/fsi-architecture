"""Architecture C through the flagship path: holdings as Parquet, registered as Iceberg tables, read pinned to the recorded
Iceberg snapshot IDs and written by Spark through the Neo4j connector; then the Spark exposure job with decimal
arithmetic, its hierarchy-join baseline over JDBC and its explainable Parquet export. Skipped unless the spark extra
is installed (uv run --extra spark pytest) and a JVM is on PATH; the first run downloads the jars from Maven Central."""

import json
import shutil

import pytest

from adapters.T07_postgresql import sync
from graph.reset import reset
from graph.tools import run_tool
from seed.pipeline import seed_run
from services import definitions
from services.exposure.exposure import exposure
from tests.golden.conftest import RUN, reseed, stable

pytest.importorskip("pyspark", reason="needs the spark extra: uv run --extra spark pytest")
if shutil.which("java") is None:
    pytest.skip("needs a JVM (17+) on PATH", allow_module_level=True)

from adapters.T24_iceberg import lake
from jobs.c_exposure import job

pytestmark = [pytest.mark.neo4j, pytest.mark.spark]
JUNE1, JUNE3 = "2026-06-01T12:00:00Z", "2026-06-03T00:00:00Z"
LAKE_ONLY = {"tableName", "tableSnapshotId"}  # the local path has no lake table to name
COMPARED = ("totalMinor", "currency", "direct", "groups", "breaches", "reconciliation", "hierarchyJoin")


@pytest.fixture(scope="module")
def spark(db):
    s = lake.spark_session("cf-golden-c")
    yield s
    s.stop()


def graph_snapshot(db, run):
    drv, name = db[0], db[1]
    nodes = drv.execute_query("MATCH (n {run: $run}) WHERE NOT n:SinkIssue AND NOT n:SourceWatermark "
                              "RETURN labels(n) AS l, properties(n) AS p", run=run, database_=name).records
    rels = drv.execute_query("MATCH (a {run: $run})-[r]->(b) RETURN labels(a)[0] + ':' + a.id AS a, type(r) AS t, "
                             "labels(b)[0] + ':' + b.id AS b, properties(r) AS p", run=run, database_=name).records
    norm = lambda x: json.dumps(x, sort_keys=True, default=str)
    return (sorted(norm([sorted(r["l"]), {k: v for k, v in stable(r["p"]).items() if k not in LAKE_ONLY}])
                   for r in nodes),
            sorted(norm([r["a"], r["t"], r["b"], stable(r["p"])]) for r in rels))


@pytest.fixture(scope="module")
def lake_seeded(db, spark):
    local = graph_snapshot(db, RUN)
    reset(RUN)
    sync.reset(RUN)
    rep = seed_run(RUN, quiet=True, holdings="spark", spark=spark)
    yield local, rep
    reseed()


def compared(rep):
    out = {k: rep[k] for k in COMPARED}
    out["disputed"] = [{k: d[k] for k in ("groupId", "valueMinor", "bps", "breached", "positionIds", "hopIds")}
                       for d in rep["disputed"]]
    out["unknown"] = {k: rep["unknown"][k] for k in ("valueMinor", "bps")}
    return out


def test_lake_path_builds_the_same_graph_as_local(db, lake_seeded):
    local, rep = lake_seeded
    hold = rep["holdings"]
    assert hold["balanced"] is True and hold["parked"] == {"retry": [], "quarantined": []}
    assert hold["written"] == hold["graphCounts"]
    assert graph_snapshot(db, RUN) == local


def test_snapshot_names_the_iceberg_table_snapshot_it_came_from(db, lake_seeded, spark):
    _, rep = lake_seeded
    pos = rep["holdings"]["tables"]["positions"]
    rec = db[0].execute_query("MATCH (s:Snapshot {tenant: 'N', id: 'H1'}) RETURN s.tableName AS t, "
                              "s.tableSnapshotId AS id", database_=db[1]).records[0]
    assert (rec["t"], rec["id"]) == (pos["table"], pos["snapshotId"])
    # time travel to the recorded snapshot reproduces the rows that were loaded
    pinned = lake.pinned(spark, pos).where("tenant = 'N' AND snapshotId = 'H1'").orderBy("id")
    assert [(r["id"], r["marketValueMinor"]) for r in pinned.collect()] == [
        ("H1:FUND1:S1", 2000000), ("H1:FUND1:S2", 3000000), ("H1:FUND1:S3", 5000000)]


def connector_equals_driver(session, spark, tenant, portfolio, as_of, snapshot=""):
    """The governed reads through the Spark connector return exactly what the Python driver returns."""
    snap_schema, rows_schema = job._schemas()
    params = {"tenant": tenant, "portfolioId": portfolio, "asOf": as_of, "snapshotId": snapshot}
    via_spark = [r.asDict(recursive=True) for r in lake.tool_read(spark, "exposure_snapshot", snap_schema, **params)
                 .collect()]
    via_driver = run_tool(session, "exposure_snapshot", **params)
    assert via_spark == via_driver
    definition = job.read_definition(spark, tenant, as_of)
    assert definition == definitions.resolve(session, tenant, as_of)
    params |= {"snapshotId": via_driver[0]["snapshotId"], "definitionId": definition["definitionId"], "limit": 1001}
    via_spark = [{**r.asDict(recursive=True), "valueMinor": int(r["valueMinor"])}
                 for r in lake.tool_read(spark, "position_group_assignments", rows_schema, **params).collect()]
    via_driver = run_tool(session, "position_group_assignments", **params)
    assert sorted(via_spark, key=lambda r: r["positionId"]) == sorted(via_driver, key=lambda r: r["positionId"])
    return via_driver


def test_connector_reads_equal_the_driver(lake_seeded, session, spark):
    rows = connector_equals_driver(session, spark, "N", "FUND1", JUNE1)
    assert {r["positionId"]: r["groupId"] for r in rows}["H1:FUND1:S2"] == "AT"


def test_connector_read_parameters_are_values_not_cypher(db, spark):
    # quotes and backslashes in a parameter stay data: no snapshot is found, and nothing errors
    snap_schema, _ = job._schemas()
    row = lake.tool_read(spark, "exposure_snapshot", snap_schema, tenant="N", portfolioId="F' OR true //\\",
                         asOf=JUNE1, snapshotId="").first()
    assert row["snapshotId"] is None and row["available"] == []
    with pytest.raises(Exception, match="parameters"):
        lake.tool_read(spark, "exposure_snapshot", snap_schema, tenant="N")


def test_spark_job_equals_the_python_service(lake_seeded, session, spark):
    rep = job.run_job(RUN, "N", "FUND1", JUNE1, spark=spark)
    py = exposure(session, "N", "FUND1", JUNE1, parents=sync.hierarchy_parents("N", JUNE1))
    assert compared(rep) == compared(py)
    assert rep["review"] == []
    assert rep["snapshot"]["tableSnapshotId"] == lake_seeded[1]["holdings"]["tables"]["positions"]["snapshotId"]


def test_explainable_rows_export(lake_seeded, spark):
    rep = job.run_job(RUN, "N", "FUND1", JUNE1, spark=spark)
    rows = {r["positionId"]: r for r in spark.read.parquet(str(job.ROOT / rep["export"]["parquet"])).collect()}
    assert set(rows) == {"H1:FUND1:S1", "H1:FUND1:S2", "H1:FUND1:S3"}
    s2 = rows["H1:FUND1:S2"]
    assert (s2["groupId"], s2["snapshotId"], s2["valueMinor"], s2["currency"]) == ("AT", "H1", 3000000, "USD")
    assert list(s2["pathIds"]) == ["BR-CO>AT-BR"]
    assert s2["graphVersion"] == job.graph_version()
    assert s2["tableSnapshotId"] == rep["snapshot"]["tableSnapshotId"]
    assert list(rows["H1:FUND1:S1"]["pathIds"]) == [""]  # standalone: the issuer is its own group, no hops
    table_rows = spark.sql(f"SELECT count(*) AS c FROM {rep['export']['table']} VERSION AS OF "
                           f"{rep['export']['tableSnapshotId']} WHERE asOf = '{JUNE1}'").first()["c"]
    assert table_rows >= 3


def test_spark_job_with_the_correction(lake_seeded, session, spark):
    try:
        sync.correct(RUN, "b-correction")
        assert sync.apply(RUN)["accepted"] == 1
        rep = job.run_job(RUN, "N", "FUND1", JUNE3, spark=spark)
        assert compared(rep) == compared(exposure(session, "N", "FUND1", JUNE3,
                                                  parents=sync.hierarchy_parents("N", JUNE3)))
        assert [(d["groupId"], d["valueMinor"]) for d in rep["disputed"]] == [("AT", 3000000)]
    finally:
        sync.reset(RUN)
        reset(RUN)
        seed_run(RUN, quiet=True, holdings="spark", spark=spark)


def test_spark_job_on_the_adverse_fixture(db, session, spark):
    try:
        reseed("ctest", fixtures=("c-adverse",))
        adverse = connector_equals_driver(session, spark, "T", "FUNDT", "2026-06-01T00:00:00Z")
        assert {r["status"] for r in adverse} >= {"resolved", "conflict", "circular", "missing-issuer"}
        connector_equals_driver(session, spark, "T", "FUNDT", JUNE3, "HT1")
        for as_of, snap in (("2026-06-01T00:00:00Z", ""), (JUNE3, "HT1")):
            rep = job.run_job("ctest", "T", "FUNDT", as_of, snap, spark=spark)
            py = exposure(session, "T", "FUNDT", as_of, snap, parents=sync.hierarchy_parents("T", as_of))
            assert compared(rep) == compared(py)
            assert rep["stale"] is py["stale"]
        assert rep["review"] == ["HT1:FUNDT:TS3"]
    finally:
        reset("ctest")
        sync.reset("ctest")
