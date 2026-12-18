"""T23 Apache Hadoop: historical loan-book Parquet from HDFS → recurring obligor relationships (README T23).

Source: Apache Parquet as the HDFS history holds it, one row per facility per vintage: obligor, facility, vintage,
obligorName, idScheme (current | legacy), successorObligor (the migration crosswalk's current ID for a legacy ID, null
when the crosswalk has none) and amountMinor. The file's key-value metadata carries extractedAt. On HDFS the files are
Hive-partitioned by vintage (vintage=YYYY/part-0.parquet); the live check reassembles the partitions into one table.
Normalized: one record per row: obligor, facility, vintage, resolvedObligor, gap (README "HDFS Parquet
obligor,facility,vintage").
Effect (core): a Party per resolved obligor, an Account per facility (the loan's ledger account) and HOLDS between
them, effective from the facility's vintage. Rows that do not resolve write nothing.
README acceptance ("Track coverage gaps when older identifiers change"): a legacy obligor ID is merged into a current
Party only through the crosswalk; a legacy ID the crosswalk lacks is a coverage gap, reported with its facilities and
exposure, never dropped and never guessed by name.

Live: the happy fixture is written to a real HDFS (apache/hadoop:3.4.3, NameNode and DataNode) as vintage partitions,
listed through WebHDFS, read back with `hdfs dfs -cat`, reassembled and run through the adapter.
"""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t23"
TENANT = "N"
ROOT_DIR = "/t23/loan_book"


def read(raw: bytes) -> tuple[list[dict], str]:
    t = pq.read_table(io.BytesIO(raw))
    meta = {k.decode(): v.decode() for k, v in (t.schema.metadata or {}).items()}
    rows = sorted(t.to_pylist(), key=lambda r: (r["vintage"], r["obligor"], r["facility"]))
    return rows, meta["extractedAt"]


def exchange(raw: bytes, case: str) -> Exchange:
    rows, extracted = read(raw)
    normalized, gaps = [], []
    parties: dict[str, dict] = {}
    facilities: dict[str, dict] = {}
    for r in rows:
        resolved = r["obligor"] if r["idScheme"] == "current" else r["successorObligor"]
        normalized.append({"obligor": r["obligor"], "facility": r["facility"], "vintage": int(r["vintage"]),
                           "resolvedObligor": resolved, "gap": resolved is None})
        if resolved is None:
            gaps.append({"legacyObligor": r["obligor"], "facility": r["facility"], "vintage": int(r["vintage"]),
                         "amountMinor": int(r["amountMinor"])})
            continue
        p = parties.setdefault(resolved, {"name": None, "nameVintage": -1, "vintages": set(), "legacyIds": set()})
        p["vintages"].add(int(r["vintage"]))
        if r["idScheme"] == "legacy":
            p["legacyIds"].add(r["obligor"])
        if r["idScheme"] == "current" and int(r["vintage"]) > p["nameVintage"]:
            p["name"], p["nameVintage"] = r["obligorName"], int(r["vintage"])
        elif p["name"] is None:
            p["name"] = r["obligorName"]
        facilities[r["facility"]] = {"obligor": resolved, "vintage": int(r["vintage"])}
    eff = Effect()
    env = {"version": 1, "observedAt": extracted, "run": RUN}
    for pid, p in sorted(parties.items()):
        eff.nodes.append(node("Party", {"tenant": TENANT, "id": pid}, source="hdfs-loan-book", sourceId=pid,
                              effectiveFrom=f"{min(p['vintages'])}-01-01T00:00:00Z", name=p["name"],
                              partyType="Company", **env))
    for fid, f in sorted(facilities.items()):
        eff.nodes.append(node("Account", {"tenant": TENANT, "id": fid}, source="hdfs-loan-book", sourceId=fid,
                              effectiveFrom=f"{f['vintage']}-01-01T00:00:00Z", **env))
        eff.rels.append(rel("HOLDS", ("Party", {"tenant": TENANT, "id": f["obligor"]}),
                            ("Account", {"tenant": TENANT, "id": fid}),
                            {"tenant": TENANT, "source": "hdfs-loan-book", "sourceId": f"{f['obligor']}>{fid}",
                             "version": 1},
                            effectiveFrom=f"{f['vintage']}-01-01T00:00:00Z", observedAt=extracted, run=RUN))
    recurring = [{"obligor": pid, "vintages": sorted(p["vintages"]), "viaLegacyIds": sorted(p["legacyIds"])}
                 for pid, p in sorted(parties.items()) if len(p["vintages"]) > 1]
    total = sum(int(r["amountMinor"]) for r in rows)
    gap_minor = sum(g["amountMinor"] for g in gaps)
    return Exchange(normalized=normalized, effect=eff, outcome={
        "rows": len(rows), "obligors": len(parties), "facilities": len(facilities), "recurring": recurring,
        "coverageGaps": gaps, "coverage": {"totalMinor": total, "gapMinor": gap_minor,
                                           "coveredBps": (total - gap_minor) * 10000 // total if total else 10000}})


def live_check(env) -> LiveResult:
    raw = (HERE / "fixtures/happy.parquet").read_bytes()
    table = pq.read_table(io.BytesIO(raw))
    meta = table.schema.metadata
    version = env.exec("namenode", "hdfs", "version").splitlines()[0].split()[-1]
    env.wait_for(lambda: "Live datanodes (1)" in env.exec("namenode", "hdfs", "dfsadmin", "-report", timeout=180),
                 300, 5)
    env.exec("namenode", "hdfs", "dfs", "-rm", "-r", "-f", ROOT_DIR, timeout=180)
    vintages = sorted(set(table.column("vintage").to_pylist()))
    for v in vintages:
        part = table.filter(pa.compute.equal(table.column("vintage"), v)).drop_columns(["vintage"])
        buf = io.BytesIO()
        pq.write_table(part, buf)
        path = f"{ROOT_DIR}/vintage={v}"
        env.exec("namenode", "sh", "-c", f"base64 -d > /tmp/part.parquet && hdfs dfs -mkdir -p {path} && "
                 f"hdfs dfs -put -f /tmp/part.parquet {path}/part-0.parquet",
                 stdin=base64.b64encode(buf.getvalue()).decode(), timeout=180)
    port = env.port("namenode", 9870)
    st, body = env.http("GET", f"http://127.0.0.1:{port}/webhdfs/v1{ROOT_DIR}?op=LISTSTATUS")
    if st != 200:
        raise RuntimeError(f"WebHDFS LISTSTATUS: HTTP {st} {body[:200]!r}")
    listed = sorted(s["pathSuffix"] for s in json.loads(body)["FileStatuses"]["FileStatus"])
    parts = []
    for d in listed:
        v = int(d.split("=", 1)[1])
        b64 = env.exec("namenode", "sh", "-c", f"hdfs dfs -cat {ROOT_DIR}/{d}/part-0.parquet | base64 | tr -d '\\n'",
                       timeout=180)
        t = pq.read_table(io.BytesIO(base64.b64decode(b64)))
        parts.append(t.append_column("vintage", pa.array([v] * t.num_rows, pa.int32())))
    back = pa.concat_tables(parts).select(table.column_names).replace_schema_metadata(meta)
    out = io.BytesIO()
    pq.write_table(back, out)
    return LiveResult(version=version, exchange=exchange(out.getvalue(), "happy"),
                      detail={"partitions": listed, "rows": back.num_rows})


CONTRACT = Contract(
    id="T23",
    source_format="Apache Parquet (Hive-partitioned by vintage on HDFS): obligor, facility, vintage, obligorName, "
                  "idScheme, successorObligor, amountMinor; extractedAt in the file's key-value metadata",
    ontology="core",
    cases=[Case("happy", "fixtures/happy.parquet",
                "Three facilities over two vintages: one obligor recurs across 2022 and 2024 and becomes one Party "
                "holding both facility accounts."),
           Case("edge", "fixtures/edge.parquet",
                "README acceptance: a 2018 legacy ID that the crosswalk maps joins the current obligor (three "
                "vintages, one Party); a 2017 legacy ID with no crosswalk entry is a coverage gap reported with its "
                "exposure, not merged by its similar name and not dropped.")],
    exchange=exchange,
    live=Live(kind="service", version="3.4.3", check=live_check, compose="live/compose.yml",
              note="apache/hadoop:3.4.3 NameNode + DataNode (amd64 image under emulation on arm64), replication 1"),
    activation="Read the loan-book history's vintage partitions from HDFS (WebHDFS or the Spark reader) with the "
               "migration crosswalk joined as successorObligor; the adapter needs the seven columns and the "
               "extractedAt metadata key, nothing else.",
    upstream="Apache Hadoop 3.4.3; Apache Parquet format 2 (pyarrow writer)",
    license="Apache-2.0",
)
