"""Architecture D evaluation at a fixed review budget, with paired day-level bootstrap intervals.

Every model ranks each test day's payments by score, highest first, ties broken by payment ID (deterministic), and
the top 1% of that day's payments (rounded up) are reviewed. Measured on the test days with labels as known at the
end of day 180:
- precision: confirmed share of reviewed payments; recall: share of confirmed payments reviewed;
- lossCaptured: share of confirmed payment value that was reviewed (an opportunity estimate: only observed
  interventions can establish prevented loss);
- calibration: Brier score and expected calibration error (10 equal-width bins) over all test payments;
- latency: feature extraction and scoring per payment.
Intervals resample the 20 test days with replacement (1,000 draws, fixed seed); differences between models are paired
(the same draw for both). Zero or negative lift is reported as measured. The unseen-network slice holds test payments
whose payer's device component, at the start of the decision day, contains no account seen in the training window.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from jobs.d_lift import data
from jobs.d_lift.features import out_dir

DRAWS = 1000
SEED = 11
BINS = 10
METRICS = ("precision", "recall", "lossCaptured", "brier", "ece")


def rank(test: pd.DataFrame, scores: pd.DataFrame) -> pd.DataFrame:
    """test rows joined to one model's scores, ranked within each day; selected = inside the daily budget."""
    f = test.merge(scores[["paymentId", "score"]], on="paymentId", how="left", validate="one_to_one")
    if f["score"].isna().any():
        raise ValueError("a test payment has no score")
    f = f.sort_values(["day", "score", "paymentId"], ascending=[True, False, True], kind="mergesort")
    f["dayRank"] = f.groupby("day").cumcount() + 1
    budget = f.groupby("day")["paymentId"].transform("size").map(lambda n: math.ceil(n * data.REVIEW_SHARE))
    f["selected"] = f["dayRank"] <= budget
    return f.reset_index(drop=True)


def day_sums(f: pd.DataFrame) -> pd.DataFrame:
    """Per-day sufficient statistics: everything a metric needs, so a bootstrap draw is a sum over days."""
    y, s, sel = f["label"].astype(float), f["score"], f["selected"]
    amt = f["amountMinor"].astype(float)
    cols = {"n": 1.0, "reviewed": sel.astype(float), "tp": (sel & (y == 1)).astype(float), "pos": y,
            "capAmt": amt.where(sel & (y == 1), 0.0), "posAmt": amt.where(y == 1, 0.0), "sq": (s - y) ** 2}
    b = np.minimum((s * BINS).astype(int), BINS - 1)
    for k in range(BINS):
        cols[f"bn{k}"] = (b == k).astype(float)
        cols[f"bs{k}"] = s.where(b == k, 0.0)
        cols[f"by{k}"] = y.where(b == k, 0.0)
    return pd.DataFrame(cols).assign(day=f["day"].to_numpy()).groupby("day").sum().sort_index()


def metrics_from(sums: np.ndarray, names: list[str]) -> dict[str, np.ndarray]:
    """sums: [..., columns] totals; returns metric arrays over the leading dimensions."""
    c = {n: sums[..., i] for i, n in enumerate(names)}
    safe = lambda a, b: np.divide(a, b, out=np.zeros_like(a), where=b > 0)
    ece = sum(np.abs(c[f"by{k}"] - c[f"bs{k}"]) for k in range(BINS))
    return {"precision": safe(c["tp"], c["reviewed"]), "recall": safe(c["tp"], c["pos"]),
            "lossCaptured": safe(c["capAmt"], c["posAmt"]), "brier": safe(c["sq"], c["n"]), "ece": safe(ece, c["n"])}


def interval(a: np.ndarray) -> list[float]:
    return [round(float(np.percentile(a, 2.5)), 4), round(float(np.percentile(a, 97.5)), 4)]


def unseen_slice(run: str, test: pd.DataFrame) -> pd.Series:
    """True for test payments whose payer's day-start component has no account seen in the training window."""
    d = out_dir(run)
    m = data.manifest(run)
    start = pd.Timestamp(m["start"])
    train_end = start + pd.Timedelta(days=data.SPLITS["train"][1])
    feats = pd.read_parquet(d / "features.parquet", columns=["payerId", "day"])
    seen = set(feats.loc[feats["day"] <= data.SPLITS["train"][1], "payerId"])
    edges = pd.read_parquet(d / "edges.parquet")
    ids = pd.read_parquet(d / "id_map.parquet")
    acc = dict(zip(ids["index"], ids["id"]))
    early = edges[pd.to_datetime(edges["firstSeenAt"], utc=True) < train_end]
    seen |= {acc[i] for i in early["src"]}
    comps = pd.read_parquet(d / "components.parquet")
    comps = comps[comps["day"].isin(test["day"].unique())]
    members = comps.groupby(["day", "componentId"])["accountId"].agg(set)
    where = dict(zip(zip(comps["day"], comps["accountId"]), comps["componentId"]))
    out = []
    for day, payer in zip(test["day"], test["payerId"]):
        cid = where.get((day, payer))
        group = members[(day, cid)] if cid is not None else {payer}
        out.append(not (group & seen))
    return pd.Series(out, index=test.index)


def evaluate(run: str, scores: pd.DataFrame, baseline: str = "xgb-baseline") -> dict:
    test = data.frame(run, "test")
    ranked = {m: rank(test, s[s["split"] == "test"]) for m, s in scores.groupby("model")}
    names = None
    per_day = {}
    for m, f in ranked.items():
        s = day_sums(f)
        names = list(s.columns)
        per_day[m] = s.to_numpy()
    days = len(next(iter(per_day.values())))
    rng = np.random.default_rng(SEED)
    draws = rng.integers(0, days, size=(DRAWS, days))
    point = {m: {k: float(v) for k, v in metrics_from(a.sum(0), names).items()} for m, a in per_day.items()}
    boot = {m: metrics_from(a[draws].sum(1), names) for m, a in per_day.items()}
    slice_mask = unseen_slice(run, test)
    models = {}
    for m, f in ranked.items():
        sl = f.merge(pd.DataFrame({"paymentId": test["paymentId"], "unseen": slice_mask}), on="paymentId")
        u = sl[sl["unseen"]]
        models[m] = {
            **{k: round(point[m][k], 4) for k in METRICS},
            "ci95": {k: interval(boot[m][k]) for k in METRICS},
            "reviewed": int(f["selected"].sum()), "confirmedReviewed": int((f["selected"] & (f["label"] == 1)).sum()),
            "unseenNetworks": {"payments": len(u), "confirmed": int(u["label"].sum()),
                               "reviewed": int(u["selected"].sum()),
                               "confirmedReviewed": int((u["selected"] & (u["label"] == 1)).sum()),
                               "recall": round(float((u["selected"] & (u["label"] == 1)).sum()
                                                     / max(1, u["label"].sum())), 4)},
        }
    lift = {}
    for m in ranked:
        if m == baseline:
            continue
        lift[f"{m} vs {baseline}"] = {k: {"difference": round(point[m][k] - point[baseline][k], 4),
                                          "ci95": interval(boot[m][k] - boot[baseline][k])} for k in METRICS}
    return {
        "test": {"days": days, "payments": len(test), "confirmed": int(test["label"].sum()),
                 "confirmedValueMinor": int(test.loc[test["label"] == 1, "amountMinor"].sum()),
                 "unseenNetworkPayments": int(slice_mask.sum())},
        "reviewBudget": {"rule": "top 1% of each day's payments, rounded up", "tieBreak": "score desc, paymentId asc",
                         "reviewSlots": int(next(iter(ranked.values()))["selected"].sum())},
        "bootstrap": {"unit": "test day", "draws": DRAWS, "seed": SEED, "paired": True},
        "models": models, "lift": lift, "ranked": ranked,
    }
