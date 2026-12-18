"""T16 Apache Airflow: DAG runs of the graph load → a Snapshot only for runs whose every check passed (README T16).

Source: the Airflow REST API (v2) as one JSON document holding two responses for the load DAG:
  {"dagRuns": GET /api/v2/dags/{dag_id}/dagRuns,
   "taskInstances": GET /api/v2/dags/{dag_id}/dagRuns/~/taskInstances}
Each DAG run carries its partition in conf: {"dataset": ..., "watermark": ...}; the DAG sequences node loads, edge
loads, reconciliation and publication (load_nodes >> load_edges >> reconcile >> publish), as the Neo4j provider hook
would.
Normalized: one record per DAG run: dataset, runId, watermark, status (README "DAG run JSON
dataset,runId,watermark,status").
Effect (core): a Snapshot per run that may be read, id <dataset>@<runId>, effectiveFrom = the watermark it covers,
publishedAt = the run's logical date. Nothing else; a run that is not exposed writes nothing.
README acceptance ("Partition by run ID and expose a snapshot only after all checks pass"): each run is its own
partition (a manual rerun of the same watermark is a different run ID), and a run is exposed only when all four
tasks of that run succeeded. The DAG run's own state is not enough: a run marked success with a skipped
reconciliation is withheld, as are failed and still-running runs, each with its reason.

Live: the happy fixture's runs are triggered (same run IDs, logical dates and conf) on a real Airflow 3.4.1
(apache/airflow:slim-3.4.1, `airflow standalone`, SQLite, loopback); the adapter reads the API's own answer.
Timestamps the scheduler assigns (start and end dates) are not read.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node

HERE = Path(__file__).parent
RUN = "x-t16"
TENANT = "N"
DAG_ID = "t16_graph_load"
CHECKS = ("load_nodes", "load_edges", "reconcile", "publish")


def _z(ts: str) -> str:
    return ts.replace("+00:00", "Z")


def exchange(raw: bytes, case: str) -> Exchange:
    doc = json.loads(raw)
    runs = sorted(doc["dagRuns"]["dag_runs"], key=lambda r: r["dag_run_id"])
    tasks: dict[str, dict[str, str | None]] = {}
    for ti in doc["taskInstances"]["task_instances"]:
        tasks.setdefault(ti["dag_run_id"], {})[ti["task_id"]] = ti["state"]
    normalized, exposed, withheld = [], [], []
    eff = Effect()
    for r in runs:
        conf = r.get("conf") or {}
        rec = {"dataset": conf.get("dataset"), "runId": r["dag_run_id"], "watermark": conf.get("watermark"),
               "status": r["state"]}
        normalized.append(rec)
        states = tasks.get(r["dag_run_id"], {})
        failing = next(((t, states.get(t)) for t in CHECKS if states.get(t) != "success"), None)
        if not rec["dataset"] or not rec["watermark"]:
            withheld.append({"runId": rec["runId"], "reason": "conf lacks dataset or watermark"})
        elif failing:
            withheld.append({"runId": rec["runId"], "runState": r["state"],
                             "reason": f"{failing[0]} {failing[1] or 'not started'}"})
        else:
            sid = f"{rec['dataset']}@{rec['runId']}"
            exposed.append(sid)
            logical = _z(r["logical_date"])
            eff.nodes.append(node("Snapshot", {"tenant": TENANT, "id": sid}, source="airflow",
                                  sourceId=f"{r['dag_id']}/{rec['runId']}", version=1, observedAt=logical,
                                  effectiveFrom=_z(rec["watermark"]), run=RUN, publishedAt=logical))
    latest: dict[str, dict] = {}
    for n in eff.nodes:
        ds = n["key"]["id"].split("@")[0]
        if ds not in latest or n["props"]["effectiveFrom"] > latest[ds]["watermark"]:
            latest[ds] = {"snapshotId": n["key"]["id"], "watermark": n["props"]["effectiveFrom"]}
    return Exchange(normalized=normalized, effect=eff,
                    outcome={"runs": len(runs), "exposed": exposed, "withheld": withheld,
                             "readableSnapshot": dict(sorted(latest.items()))})


def live_check(env) -> LiveResult:
    base = f"http://127.0.0.1:{env.port('airflow', 8080)}"
    env.wait_for(lambda: env.http("GET", f"{base}/api/v2/monitor/health")[0] == 200, 300, 3)
    status, body = env.http("GET", f"{base}/auth/token")
    token = json.loads(body)["access_token"] if status in (200, 201) else None
    h = {"Authorization": f"Bearer {token}"} if token else {}
    version = json.loads(env.http("GET", f"{base}/api/v2/version", headers=h)[1])["version"]
    env.wait_for(lambda: env.http("GET", f"{base}/api/v2/dags/{DAG_ID}", headers=h)[0] == 200, 300, 3)
    env.http("PATCH", f"{base}/api/v2/dags/{DAG_ID}", {"is_paused": False}, headers=h)
    fixture = json.loads((HERE / "fixtures/happy.airflow.json").read_text())
    for r in fixture["dagRuns"]["dag_runs"]:
        st, b = env.http("POST", f"{base}/api/v2/dags/{DAG_ID}/dagRuns",
                         {"dag_run_id": r["dag_run_id"], "logical_date": r["logical_date"], "conf": r["conf"]},
                         headers=h)
        if st not in (200, 201):
            raise RuntimeError(f"trigger {r['dag_run_id']}: HTTP {st} {b[:300]!r}")
    want = len(fixture["dagRuns"]["dag_runs"])

    def finished():
        d = json.loads(env.http("GET", f"{base}/api/v2/dags/{DAG_ID}/dagRuns?limit=100", headers=h)[1])
        done = [x for x in d["dag_runs"] if x["state"] in ("success", "failed")]
        return d if len(done) == want else None

    t0 = time.monotonic()
    runs = env.wait_for(finished, 420, 5)
    tis = json.loads(env.http("GET", f"{base}/api/v2/dags/{DAG_ID}/dagRuns/~/taskInstances?limit=100",
                              headers=h)[1])
    raw = json.dumps({"dagRuns": runs, "taskInstances": tis}).encode()
    return LiveResult(version=version, exchange=exchange(raw, "happy"),
                      detail={"runs": len(runs["dag_runs"]), "taskInstances": len(tis["task_instances"]),
                              "secondsToFinish": round(time.monotonic() - t0, 1)})


CONTRACT = Contract(
    id="T16",
    source_format="Airflow REST API v2 JSON: dagRuns and dagRuns/~/taskInstances responses of the load DAG",
    ontology="core",
    cases=[Case("happy", "fixtures/happy.airflow.json",
                "Two daily load runs each finish all four tasks; each becomes a readable Snapshot for its watermark."),
           Case("edge", "fixtures/edge.airflow.json",
                "README acceptance: only the run whose four tasks all succeeded is exposed. A failed reconciliation, "
                "a rerun still publishing, and a run marked success with a skipped reconciliation are withheld with "
                "their reasons; reports keep reading the June 1 snapshot. The partial batch never reaches them.")],
    exchange=exchange,
    live=Live(kind="service", version="3.4.1", check=live_check, compose="live/compose.yml",
              note="apache/airflow:slim-3.4.1 `airflow standalone` (SQLite, LocalExecutor), mem_limit 1.5g"),
    activation="Point the adapter at the Airflow API (GET dagRuns and dagRuns/~/taskInstances of the graph load "
               "DAG) with a read-only token; the DAG must carry dataset and watermark in conf and name its tasks "
               "load_nodes, load_edges, reconcile and publish.",
    upstream="Apache Airflow 3.4.1 REST API v2",
    license="Apache-2.0",
)
