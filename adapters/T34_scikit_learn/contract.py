"""T34 scikit-learn: graph-derived features added to a classifier pipeline, judged out of time (README T34).

Source: a feature matrix X and label vector y as CSV (one row per scored entity): id, network, observedAt, split
(train or oot), base features amountZ and velocity, graph features sharedDevices and hopsToCase (counts and distance
from Neo4j), label, and the two pipelines' scores scoreBase and scoreGraph. The scores are what scikit-learn produces
(score()): StandardScaler + LogisticRegression (lbfgs, alpha=1.0) fitted on the clean training rows, once on the base
features and once on base + graph features, probabilities rounded to 4 places.

Normalized: one record per row: id, network, split, label, scoreBase, scoreGraph.
Effect: none (the scores feed a model decision; nothing is written to the graph).
Outcome: out-of-time ROC AUC of both pipelines and the incremental lift, overall and split into networks seen in
training and networks never seen ("How well does the score work on new networks?"), plus training rows refused as
leakage.

Edge (README acceptance: "Use out-of-time evaluation and report performance on previously unseen networks"): two rows
labelled train are dated after the out-of-time window opens; they are refused as leakage (excluded from fitting and
from every metric) and listed. Metrics on unseen networks are reported separately from seen ones.

Live (library): scikit-learn at the pinned version refits both pipelines on the happy fixture's X and y and scores
every row; the adapter runs on that output, which must equal expected/happy.json.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
BASE = ["amountZ", "velocity"]
GRAPH = ["sharedDevices", "hopsToCase"]
COLUMNS = ["id", "network", "observedAt", "split", *BASE, *GRAPH, "label", "scoreBase", "scoreGraph"]


def read(raw: bytes) -> list[dict]:
    rows = list(csv.DictReader(io.StringIO(raw.decode())))
    for r in rows:
        if r["split"] not in ("train", "oot") or r["label"] not in ("0", "1"):
            raise ValueError(f"{r['id']}: split must be train|oot and label 0|1")
    return rows


def leakage(rows: list[dict]) -> list[str]:
    """Training rows observed at or after the first out-of-time row: they would leak the future into the fit."""
    start = min((r["observedAt"] for r in rows if r["split"] == "oot"), default=None)
    return sorted(r["id"] for r in rows if r["split"] == "train" and start and r["observedAt"] >= start)


def auc(pairs: list[tuple[float, int]]) -> float | None:
    """ROC AUC by pairwise comparison (ties count one half); None when one class is missing."""
    pos = [s for s, y in pairs if y == 1]
    neg = [s for s, y in pairs if y == 0]
    if not pos or not neg:
        return None
    wins = sum(1.0 if p > n else 0.5 if p == n else 0.0 for p in pos for n in neg)
    return round(wins / (len(pos) * len(neg)), 4)


def _metrics(rows: list[dict]) -> dict:
    b = auc([(float(r["scoreBase"]), int(r["label"])) for r in rows])
    g = auc([(float(r["scoreGraph"]), int(r["label"])) for r in rows])
    return {"rows": len(rows), "positives": sum(r["label"] == "1" for r in rows), "aucBase": b, "aucGraph": g,
            "lift": round(g - b, 4) if b is not None and g is not None else None}


def exchange(raw: bytes, case: str) -> Exchange:
    rows = read(raw)
    leaked = leakage(rows)
    train = [r for r in rows if r["split"] == "train" and r["id"] not in leaked]
    oot = [r for r in rows if r["split"] == "oot"]
    seen = {r["network"] for r in train}
    normalized = sorted(({"id": r["id"], "network": r["network"], "split": r["split"], "label": int(r["label"]),
                          "scoreBase": float(r["scoreBase"]), "scoreGraph": float(r["scoreGraph"])} for r in rows),
                        key=lambda r: r["id"])
    outcome = {"trainRows": len(train), "leakage": leaked, "outOfTime": _metrics(oot),
               "seenNetworks": _metrics([r for r in oot if r["network"] in seen]),
               "unseenNetworks": _metrics([r for r in oot if r["network"] not in seen]),
               "unseenNetworkIds": sorted({r["network"] for r in oot} - seen)}
    return Exchange(normalized=normalized, effect=None, outcome=outcome)


def score(raw: bytes) -> bytes:
    """Fit both pipelines with scikit-learn on the clean training rows and score every row (the product step)."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    rows = read(raw)
    leaked = set(leakage(rows))
    train = [r for r in rows if r["split"] == "train" and r["id"] not in leaked]
    y = [int(r["label"]) for r in train]
    for col, feats in (("scoreBase", BASE), ("scoreGraph", BASE + GRAPH)):
        model = make_pipeline(StandardScaler(), LogisticRegression(alpha=1.0, solver="lbfgs"))
        model.fit([[float(r[f]) for f in feats] for r in train], y)
        probs = model.predict_proba([[float(r[f]) for f in feats] for r in rows])[:, 1]
        for r, p in zip(rows, probs, strict=True):
            r[col] = f"{p:.4f}"
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows({c: r[c] for c in COLUMNS} for r in rows)
    return buf.getvalue().encode()


def live_check(env) -> LiveResult:
    import sklearn

    raw = (HERE / "fixtures/happy.csv").read_bytes()
    rows = read(raw)
    blank = "\n".join([",".join(COLUMNS)] + [",".join("" if c.startswith("score") else r[c] for c in COLUMNS)
                                             for r in rows]) + "\n"
    scored = score(blank.encode())
    return LiveResult(version=sklearn.__version__, exchange=exchange(scored, "happy"),
                      detail={"rows": len(rows), "pipeline": "StandardScaler + LogisticRegression(lbfgs, alpha=1.0)",
                              "identicalToFixture": scored == raw})


CONTRACT = Contract(
    id="T34",
    source_format="CSV feature matrix X, label vector y and pipeline scores (scikit-learn 1.10 predict_proba)",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.csv",
                "Twelve training rows (networks N1–N3) and eight out-of-time rows, four of them on networks N4 and N5 "
                "never seen in training. Adding the graph features (shared devices, hops to a case) lifts "
                "out-of-time AUC, reported separately for seen and unseen networks."),
           Case("edge", "fixtures/edge.csv",
                "README acceptance: out-of-time evaluation on previously unseen networks. Two rows labelled train are "
                "dated inside the out-of-time window: they are refused as leakage, kept out of the fit and the "
                "metrics, and listed. Performance on a production-sized set of new networks is not shown by a "
                "twenty-row fixture.")],
    exchange=exchange,
    live=Live(kind="library", version="1.10.0", check=live_check,
              note="scikit-learn 1.10.0 in-process: refit both pipelines on the happy X and y, score, evaluate"),
    live_blocker=None,
    activation="Export X (with the graph features from Neo4j as of each row's observedAt) and y as this CSV, run "
               "score() or the existing pipeline to fill scoreBase and scoreGraph, and evaluate with exchange().",
    upstream="scikit-learn 1.10.0",
    license="BSD-3-Clause",
)
