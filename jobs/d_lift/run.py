"""Architecture D end to end: features, the XGBoost pair, the PyTorch models, evaluation, and the record served by
GET /models/compare.

1. features (jobs/d_lift/features.py) from the graph through the canonical tools;
2. P7's features from the reference run (same tools, same clocks), so the console can show one explained payment;
3. XGBoost and PyTorch in separate processes (each bundles its own OpenMP runtime on macOS);
4. evaluation at the daily review budget with paired day-level bootstrap intervals;
5. one ModelRun node (the report) and the test-day scores as ModelScore nodes linked to their payments, written
   through the canonical write tools; the report also goes to evidence/runs/<run>/d-models.json.

Usage: uv run --extra models python -m jobs.d_lift.run --run std42 [--reuse-features] [--explain-run demo42]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta

import pandas as pd

from graph.connection import assert_run_id, driver
from graph.ontology import Ontology
from graph.tools import run_tool
from jobs.d_lift import data, evaluate, features

ROOT = features.ROOT
EVIDENCE = ROOT / "evidence/runs"
SCORE_BATCH = 2000
NOTES = [
    "Captured historical loss is an opportunity estimate. Only observed interventions can establish prevented loss.",
    ("Labels are confirmed cases known within 20 days of the decision, as known at each split's cutoff; truth from "
     "the generator is never a model input or a label."),
    "Synthetic data. A network link is a reason to review, not proof of fraud.",
]


def _child(module: str, run: str) -> None:
    subprocess.run([sys.executable, "-m", module, "--run", run], check=True, cwd=ROOT)


def explain_input(run: str, explain_run: str | None, payment: str = "P7") -> dict | None:
    if not explain_run:
        return None
    try:
        f = features.single_payment("N", explain_run, payment)
    except (IndexError, KeyError):
        return None  # the reference run is not loaded
    return {"run": explain_run, "paymentId": payment, "features": {c: f[c] for c in features.FEATURES},
            "decisionAt": f["decisionAt"]}


def split_dates(m: dict) -> dict:
    start = features.parse(m["start"])
    day = lambda n: features.ts(start + timedelta(days=n - 1))
    out = {}
    for name, (lo, hi, labels) in data.SPLITS.items():
        out[name] = {"days": [lo, hi], "from": day(lo), "to": day(hi + 1), "labelsKnownBy": day(labels + 1)}
    out["maturation"] = [[81, 100], [121, 140]]
    out["finalOutcomes"] = [161, 180]
    return out


def write_graph(tenant: str, run: str, model_run_id: str, report: dict, ranked: dict) -> int:
    drv, db = driver(write=True)
    written = 0
    with drv, drv.session(database=db) as s:
        run_tool(s, "model_run_upsert", tenant=tenant, run=run, modelRunId=model_run_id,
                 createdAt=report["createdAt"], dataRun=run, featureVersion=report["featureVersion"],
                 ontologyVersion=report["ontologyVersion"], report=json.dumps(report, sort_keys=True))
        rows = pd.concat([f.assign(model=m) for m, f in ranked.items()], ignore_index=True)
        for i in range(0, len(rows), SCORE_BATCH):
            b = rows.iloc[i:i + SCORE_BATCH]
            written += run_tool(s, "model_scores_upsert", tenant=tenant, modelRunId=model_run_id,
                                paymentIds=b["paymentId"].tolist(), models=b["model"].tolist(),
                                scores=[float(x) for x in b["score"]], dayRanks=[int(x) for x in b["dayRank"]],
                                selected=[bool(x) for x in b["selected"]])[0]["written"]
    return written


def run_models(run: str, reuse_features: bool = False, explain_run: str | None = "demo42") -> dict:
    assert_run_id(run)
    t0 = time.perf_counter()
    d = features.out_dir(run)
    fman = data.manifest(run) if reuse_features and (d / "manifest.json").exists() else features.build(run)
    t1 = time.perf_counter()
    ex = explain_input(run, explain_run)
    (d / "explain_input.json").unlink(missing_ok=True)
    if ex:
        (d / "explain_input.json").write_text(json.dumps(ex, indent=2) + "\n")
    _child("jobs.d_lift.train_xgb", run)
    _child("jobs.d_lift.train_torch", run)
    t2 = time.perf_counter()
    scores = pd.concat([pd.read_parquet(d / "scores_xgb.parquet"), pd.read_parquet(d / "scores_torch.parquet")])
    ev = evaluate.evaluate(run, scores)
    ranked = ev.pop("ranked")
    models = {**json.loads((d / "report_xgb.json").read_text()), **json.loads((d / "report_torch.json").read_text())}
    explanation = None
    if ex:
        explanation = {"paymentId": ex["paymentId"], "run": ex["run"], "decisionAt": ex["decisionAt"],
                       "features": ex["features"],
                       "models": {m: v.pop("explanation") for m, v in models.items() if "explanation" in v}}
    for v in models.values():
        trials = v["tuning"].pop("trials")
        v["tuning"]["bestValidationAP"] = round(max(t["validationAP"] for t in trials), 4)
    digest = hashlib.sha256(json.dumps([fman["sha256"], {m: v["version"] for m, v in sorted(models.items())}],
                                       sort_keys=True).encode()).hexdigest()[:12]
    model_run_id = f"d-{run}-{digest}"
    onto = Ontology.load().doc
    report = {
        "modelRunId": model_run_id, "dataRun": run, "tenant": fman["tenant"],
        "createdAt": features.ts(datetime.now(UTC)), "ontologyVersion": onto["version"],
        "featureVersion": fman["featureVersion"], "labelHorizonDays": fman["labelHorizonDays"],
        "splits": split_dates(fman), "features": fman["features"],
        "featureSets": {"baseline": fman["baseline"], "graph": fman["graph"]},
        **ev,
        "modelVersions": {m: {k: v[k] for k in ("kind", "featureSet", "version", "params", "tuning")}
                          for m, v in models.items()},
        "latency": {"featureQueryMsPerPayment": fman["latency"]["featureQueryMsPerPayment"],
                    "componentSecondsPerDay": fman["latency"]["componentSecondsPerDay"],
                    "scoringMsPerPayment": {m: v["scoringMsPerPayment"] for m, v in models.items()}},
        "explanation": explanation, "notes": NOTES,
    }
    written = write_graph(fman["tenant"], run, model_run_id, report, ranked)
    report["timings"] = {"featuresSeconds": round(t1 - t0, 1), "trainingSeconds": round(t2 - t1, 1),
                         "evaluationAndWriteSeconds": round(time.perf_counter() - t2, 1), "scoresWritten": written}
    (EVIDENCE / run).mkdir(parents=True, exist_ok=True)
    (EVIDENCE / run / "d-models.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="std42")
    ap.add_argument("--reuse-features", action="store_true")
    ap.add_argument("--explain-run", default="demo42")
    a = ap.parse_args(argv)
    rep = run_models(a.run, a.reuse_features, a.explain_run or None)
    print(json.dumps({"modelRunId": rep["modelRunId"], "test": rep["test"],
                      "models": {m: {k: v[k] for k in ("precision", "recall", "lossCaptured", "brier", "ci95")}
                                 for m, v in rep["models"].items()},
                      "lift": rep["lift"], "explanation": rep["explanation"], "timings": rep["timings"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
