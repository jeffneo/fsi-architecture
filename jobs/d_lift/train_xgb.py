"""Architecture D XGBoost pair: the baseline columns and the graph columns, trained with an identical tuning budget.

Both models search the same 12 configurations (one seeded draw from one grid), each fitted on the training days and
scored on the validation days; the configuration with the best validation average precision is kept. Then each scores
validation and test, and explains the reference run's payment (P7) with per-feature contributions (SHAP values from the trees).
Runs in its own process (see jobs/d_lift/data.py).

Usage: uv run --extra models python -m jobs.d_lift.train_xgb --run std42
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time

import numpy as np
import pandas as pd
import xgboost as xgb

from jobs.d_lift import data
from jobs.d_lift.features import out_dir

BUDGET = 12
GRID = {"max_depth": [2, 3, 4, 6], "eta": [0.03, 0.1, 0.3], "rounds": [100, 300], "min_child_weight": [1, 5, 20],
        "subsample": [0.7, 1.0]}
MODELS = {"xgb-baseline": "baseline", "xgb-graph": "graph"}


def configurations() -> list[dict]:
    r = random.Random(7)
    seen, out = set(), []
    while len(out) < BUDGET:
        c = {k: r.choice(v) for k, v in GRID.items()}
        key = tuple(sorted(c.items()))
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out


def fit(x, y, c: dict):
    params = {"objective": "binary:logistic", "eval_metric": "aucpr", "tree_method": "hist", "nthread": 4, "seed": 0,
              "max_depth": c["max_depth"], "eta": c["eta"], "min_child_weight": c["min_child_weight"],
              "subsample": c["subsample"]}
    return xgb.train(params, xgb.DMatrix(x, label=y), num_boost_round=c["rounds"])


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="std42")
    a = ap.parse_args(argv)
    d = out_dir(a.run)
    (d / "models").mkdir(exist_ok=True)
    splits = {s: data.frame(a.run, s) for s in data.SPLITS}
    explain_path = d / "explain_input.json"
    explain = json.loads(explain_path.read_text()) if explain_path.exists() else None
    report, scores = {}, []
    for name, fset in MODELS.items():
        cols = data.columns(fset)
        xs = {s: data.matrix(f, cols) for s, f in splits.items()}
        ytr, yva = splits["train"]["label"].to_numpy(), splits["validation"]["label"].to_numpy()
        trials = []
        t0 = time.perf_counter()
        for c in configurations():
            booster = fit(xs["train"], ytr, c)
            trials.append({**c, "validationAP": data.average_precision(yva, booster.predict(xgb.DMatrix(xs["validation"])))})
        best = max(trials, key=lambda t: (t["validationAP"], -trials.index(t)))
        cfg = {k: best[k] for k in GRID}
        booster = fit(xs["train"], ytr, cfg)
        tune = time.perf_counter() - t0
        path = d / "models" / f"{name}.json"
        booster.save_model(path)
        out = {}
        for s in ("validation", "test"):
            t1 = time.perf_counter()
            p = booster.predict(xgb.DMatrix(xs[s]))
            out[s] = (time.perf_counter() - t1) * 1000 / max(1, len(p))
            scores.append(pd.DataFrame({"paymentId": splits[s]["paymentId"], "split": s, "model": name,
                                        "score": p.astype("float64")}))
        entry = {"kind": "XGBoost " + xgb.__version__, "featureSet": fset, "features": cols,
                 "version": hashlib.sha256(path.read_bytes()).hexdigest()[:16], "params": cfg,
                 "tuning": {"budget": BUDGET, "objective": "validation average precision", "trials": trials,
                            "seconds": round(tune, 2)},
                 "scoringMsPerPayment": round(out["test"], 5)}
        if explain:
            x = data.matrix(pd.DataFrame([explain["features"]]), cols)
            dm = xgb.DMatrix(x)
            contrib = booster.predict(dm, pred_contribs=True)[0]
            entry["explanation"] = {"score": float(booster.predict(dm)[0]),
                                    "contributions": {c: round(float(v), 4) for c, v in zip(cols, contrib[:-1])},
                                    "bias": round(float(contrib[-1]), 4), "units": "log-odds"}
        report[name] = entry
    data.write_scores(d / "scores_xgb.parquet", scores)
    (d / "report_xgb.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: {"params": v["params"], "best": max(t["validationAP"] for t in v["tuning"]["trials"])}
                      for k, v in report.items()}))
    return 0


if __name__ == "__main__":
    np.random.seed(0)
    sys.exit(main(sys.argv[1:]))
