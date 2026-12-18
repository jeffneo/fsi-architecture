"""Architecture D splits, matured labels and model matrices (pandas and NumPy only: imported by both the XGBoost and the
PyTorch processes, which must not share one process on macOS because each bundles its own OpenMP runtime).

Days of the 180-day history (README architecture D):
  1-80 train | 81-100 label maturation | 101-120 validation | 121-140 maturation | 141-160 test | 161-180 outcomes
A payment decided at t is positive when its payer's next confirmed case became known within the 20-day label horizon,
and only as seen at the split's label cutoff: training labels are what was known at the end of day 100, validation at
the end of day 140, test at the end of day 180. An outcome known later than that is not a positive for that split.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from jobs.d_lift.features import BASELINE, FEATURES, GRAPH, out_dir, parse

SPLITS = {"train": (1, 80, 100), "validation": (101, 120, 140), "test": (141, 160, 180)}
REVIEW_SHARE = 0.01  # top 1% of each day's payments
LOG_COLUMNS = ("amountMinor", "accountAgeDays", "priorHourCount", "directPriorCases", "distinctDevices30d",
               "uniquePriorConfirmedNeighbors", "filteredComponentSize")


def manifest(run: str) -> dict:
    return json.loads((out_dir(run) / "manifest.json").read_text())


def label_cutoff(run: str, split: str):
    m = manifest(run)
    return parse(m["start"]) + timedelta(days=SPLITS[split][2])


def frame(run: str, split: str) -> pd.DataFrame:
    """Feature rows of the split with their matured label (as known at the split's cutoff) and labelKnownAt."""
    d = out_dir(run)
    m = manifest(run)
    lo, hi, _ = SPLITS[split]
    f = pd.read_parquet(d / "features.parquet")
    f = f[(f["day"] >= lo) & (f["day"] <= hi)].copy()
    lab = pd.read_parquet(d / "labels.parquet")[["paymentId", "outcomeKnownAt"]]
    f = f.merge(lab, on="paymentId", how="left", validate="one_to_one")
    decision = pd.to_datetime(f["decisionAt"], utc=True)
    known = pd.to_datetime(f["outcomeKnownAt"], utc=True)
    horizon = decision + pd.Timedelta(days=m["labelHorizonDays"])
    cutoff = pd.Timestamp(label_cutoff(run, split))
    f["label"] = (known.notna() & (known <= horizon) & (known <= cutoff)).astype("int8")
    f["labelKnownAt"] = known.where(f["label"] == 1)
    return f.drop(columns=["outcomeKnownAt"]).sort_values(["day", "paymentId"]).reset_index(drop=True)


def columns(feature_set: str) -> list[str]:
    return {"baseline": BASELINE, "graph": GRAPH}[feature_set]


def matrix(f: pd.DataFrame, cols: list[str], transform: bool = False) -> np.ndarray:
    """Model inputs: only declared feature columns, never identifiers or labels."""
    unknown = set(cols) - set(FEATURES)
    if unknown:
        raise ValueError(f"not declared features: {sorted(unknown)}")
    x = f[cols].astype("float64").to_numpy()
    if transform:
        for j, c in enumerate(cols):
            if c in LOG_COLUMNS:
                x[:, j] = np.log1p(np.maximum(x[:, j], 0))
    return x


def average_precision(y: np.ndarray, s: np.ndarray) -> float:
    """Average precision with ties broken by position (stable): the tuning objective for every model."""
    order = np.argsort(-s, kind="stable")
    y = y[order]
    pos = y.sum()
    if pos == 0:
        return 0.0
    hits = np.cumsum(y)
    return float((hits[y == 1] / (np.flatnonzero(y == 1) + 1)).sum() / pos)


def write_scores(path: Path, rows: list[pd.DataFrame]) -> None:
    pd.concat(rows, ignore_index=True).to_parquet(path, index=False)
