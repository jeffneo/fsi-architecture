"""Architecture D: incremental lift from graph features at a fixed review budget (README architecture D).

The tiny proof runs against demo42 with the base install. Everything else builds a small standard history (run dtest,
multiplier 0.1) and needs the models extra: uv run --extra models pytest tests/golden/test_scene_d.py
"""

import csv
import importlib.util
import json
import math
import os
import random
import shutil
from collections import defaultdict
from datetime import datetime, timedelta

import pytest

from graph.reset import reset
from graph.tools import run_tool
from seed import generate
from seed.pipeline import seed_history

pytestmark = pytest.mark.neo4j
RUN = "dtest"
MODELS_EXTRA = all(importlib.util.find_spec(m) for m in ("pandas", "pyarrow", "xgboost", "torch"))
needs_models = pytest.mark.skipif(not MODELS_EXTRA, reason="needs the models extra: uv run --extra models pytest")
# Components come from GDS WCC; CI has no GDS licence (CF_SKIP_GDS, as in test_graph.py)
needs_gds = pytest.mark.skipif(bool(os.environ.get("CF_SKIP_GDS")), reason="GDS not licensed in this environment (CI)")


def parse(s):
    return datetime.fromisoformat(s)


# ---- tiny (README: "Tiny only proves that A1 has one prior confirmed device neighbor and zero direct cases") ----

def test_tiny_p7_one_prior_confirmed_neighbour_and_no_direct_case(session):
    [r] = run_tool(session, "payment_features", tenant="N", paymentIds=["P7"], maxDeviceDegree=25)
    assert (r["payerId"], r["uniquePriorConfirmedNeighbors"], r["directPriorCases"]) == ("A1", 1, 0)
    # A1's own case K2 (confirmed June 10) exists in the graph but only a later evaluation run may see it
    cases = run_tool(session, "account_case_outcomes", tenant="N", run="demo42", limit=100)
    assert {"accountId": "A1", "caseId": "K2", "knownAt": "2026-06-10T00:00:00Z"} in cases


@needs_gds
def test_tiny_component_is_read_from_the_day_start_projection(session):
    # A1 first used D9 at 11:55 on the decision day, so the day-start projection does not contain A1 yet
    rows = run_tool(session, "device_components_as_of", tenant="N", run="demo42", cutoff="2026-06-01T00:00:00Z",
                    maxDeviceDegree=25, graphName="cf-test-tiny")
    assert [r["accountId"] for r in rows] == ["A2"]  # A2-D9 only; PUBLIC is a flagged hub
    later = run_tool(session, "device_components_as_of", tenant="N", run="demo42", cutoff="2026-06-02T00:00:00Z",
                     maxDeviceDegree=25, graphName="cf-test-tiny")
    assert {(r["accountId"], r["componentSize"]) for r in later} == {("A1", 2), ("A2", 2)}


# ---- standard history (small) ----

@pytest.fixture(scope="module")
def history(db):
    if not MODELS_EXTRA:
        pytest.skip("needs the models extra: uv run --extra models pytest")
    from jobs.d_lift.run import run_models

    reset(RUN)
    seed_history(RUN, 42, "standard", 0.1, lambda *_: None)
    report = run_models(RUN, explain_run="demo42")
    yield report
    reset(RUN)
    shutil.rmtree(generate.OUT / RUN, ignore_errors=True)


def table(name):
    with (generate.OUT / RUN / f"{name}.csv").open(newline="") as f:
        return list(csv.DictReader(f))


@needs_models
def test_generator_is_deterministic_and_truth_stays_apart(history, db):
    a = generate.generate(RUN, 42, "standard", (), write=False, multiplier=0.1)
    b = generate.generate(RUN, 42, "standard", (), write=False, multiplier=0.1)
    assert a["combinedSha256"] == b["combinedSha256"]
    man = json.loads((generate.OUT / RUN / "manifest.json").read_text())
    assert man["combinedSha256"] == a["combinedSha256"]
    assert set(man["truth"]["sha256"]) == {"accounts.csv", "payments.csv", "generator.json"}
    assert not set(man["sha256"]) & {"truth/accounts.csv", "truth/payments.csv"}  # the loader never sees truth
    drv, name = db[0], db[1]
    leaked = drv.execute_query("MATCH (n {run: $run}) UNWIND keys(n) AS k WITH k WHERE toLower(k) CONTAINS 'ring' "
                               "OR toLower(k) CONTAINS 'fraud' OR toLower(k) IN ['role', 'household'] "
                               "RETURN collect(DISTINCT k) AS keys", run=RUN, database_=name).records[0]["keys"]
    assert leaked == []


@needs_models
def test_identifiers_carry_no_generator_metadata(history):
    import re

    assert all(re.fullmatch(r"DTEST-A\d{5}", r["id"]) for r in table("accounts"))
    assert all(re.fullmatch(r"DTEST-D\d{5}", r["id"]) for r in table("devices"))
    firsts = sorted((r["observedAt"], r["id"]) for r in table("payments") if r["version"] == "1")
    assert [i for _, i in firsts] == sorted(i for _, i in firsts)  # payment IDs follow time, not population


def _component_size(uses, shared, account, day_start):
    """Accounts in the account's component of the device graph seen before day_start, hubs removed."""
    early = [(x, d) for x, d, s in uses if s < day_start]
    deg = defaultdict(set)
    for x, d in early:
        deg[d].add(x)
    parent = {}

    def find(n):
        parent.setdefault(n, n)
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    for x, d in early:
        if not shared[d] and len(deg[d]) <= 25:
            parent[find(("a", x))] = find(("d", d))
    if ("a", account) not in parent:
        return 1
    root = find(("a", account))
    return sum(1 for n in list(parent) if n[0] == "a" and find(n) == root)


def _neighbours(uses, shared, known, account, t):
    before = [(x, d) for x, d, s in uses if s < t]
    users = defaultdict(set)
    for x, d in before:
        users[d].add(x)
    mine = {d for x, d in before if x == account}
    return {o for d in mine if not shared[d] and len(users[d]) <= 25 for o in users[d]
            if o != account and any(k < t for k in known[o])}


def oracle(sample):
    """Point-in-time features from the generated files, seeing only records strictly before each decision."""
    pays = [r for r in table("payments") if r["version"] == "1"]
    by_payer = defaultdict(list)
    for r in pays:
        by_payer[r["payerId"]].append(parse(r["observedAt"]))
    uses = [(r["accountId"], r["deviceId"], parse(r["seenAt"])) for r in table("device_use")]
    shared = {r["id"]: r["shared"] == "true" for r in table("devices")}
    known = defaultdict(list)
    for r in table("confirmations"):
        known[r["accountId"]].append(parse(r["knownAt"]))
    opened = {r["id"]: parse(r["effectiveFrom"]) for r in table("accounts")}
    payment = {r["id"]: r for r in pays}
    out = {}
    for pid in sample:
        p = payment[pid]
        a, t = p["payerId"], parse(p["observedAt"])
        out[pid] = {"amountMinor": int(p["amountMinor"]),
                    "accountAgeDays": round(max(0.0, (t - opened[a]).total_seconds() / 86400), 4),
                    "priorHourCount": sum(1 for s in by_payer[a] if t - timedelta(hours=1) <= s < t),
                    "directPriorCases": sum(1 for k in known[a] if k < t),
                    "distinctDevices30d": len({d for x, d, s in uses if x == a and t - timedelta(days=30) <= s < t}),
                    "uniquePriorConfirmedNeighbors": len(_neighbours(uses, shared, known, a, t)),
                    "filteredComponentSize": _component_size(uses, shared, a,
                                                             t.replace(hour=0, minute=0, second=0))}
    return out


@needs_models
def test_features_equal_a_point_in_time_oracle(history):
    import pandas as pd

    from jobs.d_lift.features import FEATURES, out_dir

    f = pd.read_parquet(out_dir(RUN) / "features.parquet").set_index("paymentId")
    graph_rows = f[(f["uniquePriorConfirmedNeighbors"] > 0) | (f["filteredComponentSize"] > 1)].index.tolist()
    r = random.Random(3)
    sample = sorted(set(r.sample(sorted(f.index), 150) + r.sample(sorted(graph_rows), min(150, len(graph_rows)))))
    expected = oracle(sample)
    got = {pid: {c: (round(float(f.at[pid, c]), 4) if c == "accountAgeDays" else int(f.at[pid, c]))
                 for c in FEATURES} for pid in sample}
    assert got == expected
    assert sum(1 for p in sample if expected[p]["uniquePriorConfirmedNeighbors"] > 0) > 10  # the signal is exercised


@needs_models
def test_future_links_and_outcomes_do_not_change_features(history, db, session):
    import pandas as pd

    from jobs.d_lift.features import out_dir

    f = pd.read_parquet(out_dir(RUN) / "features.parquet")
    row = f[f["uniquePriorConfirmedNeighbors"] > 0].iloc[0]
    before = run_tool(session, "payment_features", tenant="N", paymentIds=[row["paymentId"]], maxDeviceDegree=25)
    later = (parse(row["decisionAt"]) + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    drv, name = db[0], db[1]
    env = "tenant: 'N', source: 'test', version: 1, observedAt: datetime($t), effectiveFrom: datetime($t), run: $run"
    drv.execute_query(
        f"MATCH (a:Account {{tenant: 'N', id: $payer}}) "
        f"CREATE (d:Device {{{env}, sourceId: 'FUT', id: 'FUTURE-D', shared: false}}) "
        f"CREATE (o:Account {{{env}, sourceId: 'FUT-O', id: 'FUTURE-O'}}) "
        f"CREATE (k:Case {{{env}, sourceId: 'FUT-K', id: 'FUTURE-K', confirmedAt: datetime($t)}}) "
        f"CREATE (a)-[:USED {{{env}, sourceId: 'FUT-1', seenAt: datetime($t)}}]->(d)<-[:USED {{{env}, "
        f"sourceId: 'FUT-2', seenAt: datetime($t)}}]-(o)-[:CONFIRMED {{{env}, sourceId: 'FUT-3', knownAt: datetime($t)}}]->(k) "
        f"CREATE (a)-[:CONFIRMED {{{env}, sourceId: 'FUT-4', knownAt: datetime($t)}}]->(k)",
        payer=row["payerId"], t=later, run=RUN, database_=name)
    try:
        after = run_tool(session, "payment_features", tenant="N", paymentIds=[row["paymentId"]], maxDeviceDegree=25)
        assert after == before
    finally:
        drv.execute_query("MATCH (n {run: $run, source: 'test'}) DETACH DELETE n", run=RUN, database_=name)


@needs_models
def test_labels_are_only_outcomes_known_by_each_split_cutoff(history):
    import pandas as pd

    from jobs.d_lift import data
    from jobs.d_lift.features import out_dir

    feats = pd.read_parquet(out_dir(RUN) / "features.parquet")
    assert not {"label", "outcomeKnownAt", "labelKnownAt", "fraud", "ringId"} & set(feats.columns)
    for split in data.SPLITS:
        f = data.frame(RUN, split)
        pos = f[f["label"] == 1]
        assert len(pos) > 0
        assert (pos["labelKnownAt"] <= pd.Timestamp(data.label_cutoff(RUN, split))).all()
        assert (pos["labelKnownAt"] <= pd.to_datetime(pos["decisionAt"], utc=True) + pd.Timedelta(days=20)).all()
        assert (pos["labelKnownAt"] > pd.to_datetime(pos["decisionAt"], utc=True)).all()
    # an outcome known after the training cutoff is not a training positive, even inside the horizon
    lab = pd.read_parquet(out_dir(RUN) / "labels.parquet")
    train = data.frame(RUN, "train").merge(lab[["paymentId", "outcomeKnownAt"]], on="paymentId")
    late = pd.to_datetime(train["outcomeKnownAt"], utc=True) > pd.Timestamp(data.label_cutoff(RUN, "train"))
    assert (train.loc[late, "label"] == 0).all()


@needs_models
def test_models_use_declared_features_only(history):
    from jobs.d_lift.features import FEATURES

    sets = history["featureSets"]
    assert set(sets["baseline"]) == {"amountMinor", "accountAgeDays", "priorHourCount", "directPriorCases"}
    assert set(sets["baseline"]) < set(sets["graph"]) == set(FEATURES)
    for m, v in history["modelVersions"].items():
        assert v["featureSet"].startswith(("baseline", "graph")), m
    xgb = json.loads((generate.OUT / RUN / "d/report_xgb.json").read_text())
    torch_ = json.loads((generate.OUT / RUN / "d/report_torch.json").read_text())
    for m, v in {**xgb, **torch_}.items():
        assert set(v["features"]) <= set(FEATURES) | {"nbrConfirmedMean", "nbrConfirmedMax", "nonHubDevices"}, m


@needs_models
def test_edge_index_is_time_filtered_with_an_immutable_id_map(history):
    import numpy as np
    import pandas as pd

    from jobs.d_lift.features import id_map_append, out_dir, split_cutoffs

    d = out_dir(RUN)
    ids = pd.read_parquet(d / "id_map.parquet")
    assert list(ids["index"]) == list(range(len(ids)))
    edges = pd.read_parquet(d / "edges.parquet")
    m = json.loads((d / "manifest.json").read_text())
    previous = None
    for name, cutoff in split_cutoffs({"start": parse(m["start"])}).items():
        arr = np.load(d / f"edge_index_{name}_{cutoff:%Y%m%d}.npy")
        assert arr.dtype == np.int64 and arr.shape[0] == 2
        want = edges[pd.to_datetime(edges["firstSeenAt"], utc=True) < pd.Timestamp(cutoff)]
        assert set(zip(arr[0], arr[1])) == set(zip(want["src"], want["dst"]))
        if previous is not None:
            assert previous <= set(zip(arr[0], arr[1]))
        previous = set(zip(arr[0], arr[1]))
    grown = id_map_append(ids, [{"accountId": "NEW-A", "deviceId": "NEW-D", "firstSeenAt": "2027-01-01T00:00:00Z"}])
    assert grown.iloc[:len(ids)].equals(ids) and list(grown["index"][len(ids):]) == [len(ids), len(ids) + 1]


def test_daily_ranking_breaks_ties_by_payment_id_and_reviews_the_top_percent():
    pd = pytest.importorskip("pandas")
    from jobs.d_lift.evaluate import rank

    test = pd.DataFrame({"paymentId": [f"P{i:03d}" for i in range(250)], "day": [141] * 150 + [142] * 100,
                         "label": [0] * 250, "amountMinor": [1] * 250})
    scores = pd.DataFrame({"paymentId": test["paymentId"], "score": [0.5] * 250})
    r = rank(test, scores)
    day1 = r[r["day"] == 141]
    assert list(day1["paymentId"]) == sorted(day1["paymentId"])
    assert int(day1["selected"].sum()) == 2 and int(r[r["day"] == 142]["selected"].sum()) == 1  # ceil(1%)


@needs_models
def test_report_records_splits_budget_intervals_and_versions(history, db):
    rep = history
    s = rep["splits"]
    assert (s["train"]["days"], s["validation"]["days"], s["test"]["days"]) == ([1, 80], [101, 120], [141, 160])
    assert s["maturation"] == [[81, 100], [121, 140]] and s["finalOutcomes"] == [161, 180]
    assert rep["labelHorizonDays"] == 20 and rep["reviewBudget"]["tieBreak"] == "score desc, paymentId asc"
    assert set(rep["models"]) == {"xgb-baseline", "xgb-graph", "torch-mlp", "torch-neighbourhood"}
    xb, xg = rep["modelVersions"]["xgb-baseline"], rep["modelVersions"]["xgb-graph"]
    assert xb["tuning"]["budget"] == xg["tuning"]["budget"] == 12  # identical tuning budgets
    for m, v in rep["models"].items():
        for k, (lo, hi) in v["ci95"].items():
            assert lo <= hi, (m, k)
    for key, diff in rep["lift"].items():  # reported as measured, never clipped at zero
        model = key.split(" vs ")[0]
        for k, v in diff.items():
            assert v["difference"] == pytest.approx(rep["models"][model][k] - rep["models"]["xgb-baseline"][k],
                                                    abs=2e-4)
    slots = rep["reviewBudget"]["reviewSlots"]
    drv, name = db[0], db[1]
    per_day = drv.execute_query(
        "MATCH (s:ModelScore {run: $run, model: 'xgb-graph'})-[:SCORES]->(p:Payment) "
        "WITH date(p.observedAt) AS day, count(s) AS n, sum(CASE WHEN s.selected THEN 1 ELSE 0 END) AS k "
        "RETURN collect([n, k]) AS days", run=RUN, database_=name).records[0]["days"]
    assert all(k == math.ceil(n * 0.01) for n, k in per_day) and sum(k for _, k in per_day) == slots
    stored = drv.execute_query("MATCH (m:ModelRun {tenant: 'N', id: $id})<-[:PRODUCED_BY]-(s:ModelScore) "
                               "RETURN m.report AS report, count(s) AS scores", id=rep["modelRunId"],
                               database_=name).records[0]
    assert json.loads(stored["report"])["models"] == rep["models"]
    assert stored["scores"] == 4 * rep["test"]["payments"]
    assert rep["explanation"]["features"]["uniquePriorConfirmedNeighbors"] == 1  # P7, explained by both XGBoosts
    assert set(rep["explanation"]["models"]) == {"xgb-baseline", "xgb-graph"}


@needs_models
def test_rerun_is_deterministic(history):
    from jobs.d_lift.run import run_models

    again = run_models(RUN, reuse_features=True, explain_run="demo42")
    assert again["modelRunId"] == history["modelRunId"]
    assert again["models"] == history["models"] and again["lift"] == history["lift"]
