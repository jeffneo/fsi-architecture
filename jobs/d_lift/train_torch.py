"""Architecture D PyTorch models: a classifier on the same features as the graph XGBoost model, and a separate neighbourhood
aggregation experiment that learns from the exported edge_index instead of hand-made graph counts.

torch-mlp          an MLP on the graph feature set (log1p, standardised on the training days).
torch-neighbourhood  the same MLP plus one round of mean aggregation over the account-device edge_index as of the
                   start of the decision day: for each payer, the share of confirmed accounts (case known before the
                   day began) on each of its non-hub devices, averaged and maxed over its devices, and how many non-hub
                   devices it had. Same day-level clock and hub rule as the component feature.

Each model searches the same 4 configurations and keeps the best validation average precision. Seeds are fixed and
deterministic algorithms are on. Runs in its own process (see jobs/d_lift/data.py).

Usage: uv run --extra models python -m jobs.d_lift.train_torch --run std42
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import time

import numpy as np
import pandas as pd
import torch

from jobs.d_lift import data
from jobs.d_lift.features import MAX_DEVICE_DEGREE, out_dir

CONFIGS = [{"hidden": 16, "lr": 1e-3}, {"hidden": 16, "lr": 3e-3}, {"hidden": 32, "lr": 1e-3}, {"hidden": 32, "lr": 3e-3}]
EPOCHS = 20
BATCH = 1024
AGG = ["nbrConfirmedMean", "nbrConfirmedMax", "nonHubDevices"]


def neighbourhood(run: str, frames: dict[str, pd.DataFrame]) -> dict[str, np.ndarray]:
    """Aggregated neighbourhood inputs per payment, from the exported edges and the case outcomes known before the
    start of each decision day."""
    d = out_dir(run)
    m = data.manifest(run)
    start = pd.Timestamp(m["start"])
    id_map = pd.read_parquet(d / "id_map.parquet")
    edges = pd.read_parquet(d / "edges.parquet")
    cases = pd.read_parquet(d / "cases.parquet")
    acc = id_map[id_map["kind"] == "account"]
    acc_index = dict(zip(acc["id"], acc["index"]))
    n = len(id_map)
    src = torch.tensor(edges["src"].to_numpy(), dtype=torch.int64)
    dst = torch.tensor(edges["dst"].to_numpy(), dtype=torch.int64)
    first_day = torch.tensor(((pd.to_datetime(edges["firstSeenAt"], utc=True) - start).dt.total_seconds()
                              // 86400).to_numpy() + 1, dtype=torch.int64)  # 1-based day of the first sighting
    shared = torch.tensor(edges["shared"].to_numpy(), dtype=torch.bool)
    known_day = torch.full((n,), 10**6, dtype=torch.float64)
    for a, k in zip(cases["accountId"], cases["knownAt"]):
        if a in acc_index:
            day = (pd.Timestamp(k) - start).total_seconds() / 86400 + 1  # fractional day it became known
            known_day[acc_index[a]] = min(float(known_day[acc_index[a]]), day)
    out = {}
    for split, f in frames.items():
        feats = np.zeros((len(f), len(AGG)))
        for day, idx in f.groupby("day").indices.items():
            keep = first_day < day  # links first seen before this day started
            s, t = src[keep], dst[keep]
            deg = torch.zeros(n, dtype=torch.float64).index_add_(0, t, torch.ones(len(t), dtype=torch.float64))
            ok = ~shared[keep] & (deg[t] <= MAX_DEVICE_DEGREE)
            s, t = s[ok], t[ok]
            x = (known_day < day).to(torch.float64)  # confirmed before this day started
            dev_sum = torch.zeros(n, dtype=torch.float64).index_add_(0, t, x[s])
            dev_n = torch.zeros(n, dtype=torch.float64).index_add_(0, t, torch.ones(len(t), dtype=torch.float64))
            dev_mean = torch.where(dev_n > 0, dev_sum / dev_n.clamp(min=1), torch.zeros_like(dev_sum))
            acc_sum = torch.zeros(n, dtype=torch.float64).index_add_(0, s, dev_mean[t])
            acc_n = torch.zeros(n, dtype=torch.float64).index_add_(0, s, torch.ones(len(s), dtype=torch.float64))
            acc_max = torch.zeros(n, dtype=torch.float64).scatter_reduce_(0, s, dev_mean[t], reduce="amax",
                                                                          include_self=True)
            payers = f["payerId"].to_numpy()[idx]
            rows = torch.tensor([acc_index.get(p, -1) for p in payers], dtype=torch.int64)
            has = rows >= 0
            r = rows.clamp(min=0)
            mean = torch.where(has & (acc_n[r] > 0), acc_sum[r] / acc_n[r].clamp(min=1), torch.zeros(len(r),
                                                                                                    dtype=torch.float64))
            feats[idx] = torch.stack([mean, torch.where(has, acc_max[r], 0.0), torch.where(has, acc_n[r], 0.0)],
                                     dim=1).numpy()
        out[split] = feats
    return out


def train(x_tr, y_tr, x_va, y_va, c: dict):
    torch.manual_seed(0)
    model = torch.nn.Sequential(torch.nn.Linear(x_tr.shape[1], c["hidden"]), torch.nn.ReLU(),
                                torch.nn.Linear(c["hidden"], c["hidden"]), torch.nn.ReLU(),
                                torch.nn.Linear(c["hidden"], 1))
    pos = max(1.0, float(y_tr.sum()))
    loss_fn = torch.nn.BCEWithLogitsLoss(pos_weight=torch.tensor([(len(y_tr) - pos) / pos], dtype=torch.float32))
    opt = torch.optim.Adam(model.parameters(), lr=c["lr"])
    xt, yt = torch.tensor(x_tr, dtype=torch.float32), torch.tensor(y_tr, dtype=torch.float32)
    g = torch.Generator().manual_seed(0)
    for _ in range(EPOCHS):
        perm = torch.randperm(len(xt), generator=g)
        for i in range(0, len(xt), BATCH):
            b = perm[i:i + BATCH]
            opt.zero_grad()
            loss_fn(model(xt[b]).squeeze(1), yt[b]).backward()
            opt.step()
    return model


def predict(model, x) -> np.ndarray:
    with torch.no_grad():
        return torch.sigmoid(model(torch.tensor(x, dtype=torch.float32)).squeeze(1)).numpy().astype("float64")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="std42")
    a = ap.parse_args(argv)
    torch.use_deterministic_algorithms(True)
    torch.set_num_threads(4)
    d = out_dir(a.run)
    (d / "models").mkdir(exist_ok=True)
    frames = {s: data.frame(a.run, s) for s in data.SPLITS}
    cols = data.columns("graph")
    base = {s: data.matrix(f, cols, transform=True) for s, f in frames.items()}
    t0 = time.perf_counter()
    agg = neighbourhood(a.run, frames)
    agg_seconds = time.perf_counter() - t0
    inputs = {"torch-mlp": base, "torch-neighbourhood": {s: np.hstack([base[s], agg[s]]) for s in base}}
    report, scores = {}, []
    for name, xs in inputs.items():
        mu, sd = xs["train"].mean(0), xs["train"].std(0)
        sd[sd == 0] = 1
        xs = {s: (v - mu) / sd for s, v in xs.items()}
        ytr, yva = frames["train"]["label"].to_numpy(), frames["validation"]["label"].to_numpy()
        trials = []
        t1 = time.perf_counter()
        for c in CONFIGS:
            model = train(xs["train"], ytr, xs["validation"], yva, c)
            trials.append({**c, "validationAP": data.average_precision(yva, predict(model, xs["validation"]))})
        best = max(trials, key=lambda t: (t["validationAP"], -trials.index(t)))
        cfg = {k: best[k] for k in ("hidden", "lr")}
        model = train(xs["train"], ytr, xs["validation"], yva, cfg)
        buf = io.BytesIO()
        torch.save(model.state_dict(), buf)
        (d / "models" / f"{name}.pt").write_bytes(buf.getvalue())
        ms = {}
        for s in ("validation", "test"):
            t2 = time.perf_counter()
            p = predict(model, xs[s])
            ms[s] = (time.perf_counter() - t2) * 1000 / max(1, len(p))
            scores.append(pd.DataFrame({"paymentId": frames[s]["paymentId"], "split": s, "model": name, "score": p}))
        report[name] = {"kind": "PyTorch " + torch.__version__.split("+")[0],
                        "featureSet": "graph" if name == "torch-mlp" else "graph + neighbourhood aggregation",
                        "features": cols + (AGG if name != "torch-mlp" else []),
                        "version": hashlib.sha256(buf.getvalue()).hexdigest()[:16],
                        "params": {**cfg, "epochs": EPOCHS, "batch": BATCH, "layers": 2},
                        "tuning": {"budget": len(CONFIGS), "objective": "validation average precision",
                                   "trials": trials, "seconds": round(time.perf_counter() - t1, 2)},
                        "scoringMsPerPayment": round(ms["test"], 5)}
        if name == "torch-neighbourhood":
            report[name]["aggregationSeconds"] = round(agg_seconds, 2)
    data.write_scores(d / "scores_torch.parquet", scores)
    (d / "report_torch.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: {"params": v["params"], "best": max(t["validationAP"] for t in v["tuning"]["trials"])}
                      for k, v in report.items()}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
