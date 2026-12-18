"""Architecture D point-in-time feature table, labels, historical components and edge_index export.

Everything is read through the ontology's canonical tools (graph/tools.py), never from the generator's files:

- payment_decisions: the decision moments (first version of each payment), day by day.
- payment_features: amount, account age, prior-hour count, devices in 30 days, direct prior cases and unique prior
  confirmed device neighbours, each computed only from what was known strictly before the decision.
- device_components_as_of (GDS): weakly connected components of the account-device graph projected from links seen
  before the start of the decision day, hubs left out. A payment gets its payer's component size from that day's
  projection; the projection never sees the decision day itself (the day-level availability clock below).
- account_case_outcomes: when each confirmed case became known. Labels are stored apart from the features and are
  built for a cutoff from outcomes known by then.
- device_use_edges: account-device links with their first sighting, indexed through an immutable ID map, exported as
  int64 edge_index arrays [2, E] for the split cutoffs.

Outputs go to seed/out/<run>/d/ with a manifest of checksums, counts and timings.

Usage: uv run --extra models python -m jobs.d_lift.features --run std42
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from graph.connection import assert_run_id, driver
from graph.ontology import Ontology
from graph.tools import run_tool

ROOT = Path(__file__).resolve().parents[2]
FEATURE_VERSION = "d-features-1"
MAX_DEVICE_DEGREE = 25
BATCH = 1000
PAGE = 1_000_000

# Lookback and availability clock for every model input (README architecture D). "Decision" is the first version's
# observedAt; strictly before means an event at the same instant is not visible.
FEATURES = {
    "amountMinor": {"set": "baseline", "lookback": "the payment itself", "availableAt": "decision"},
    "accountAgeDays": {"set": "baseline", "lookback": "account effectiveFrom to decision",
                       "availableAt": "decision"},
    "priorHourCount": {"set": "baseline", "lookback": "payer's payments in [decision - 1h, decision)",
                       "availableAt": "decision"},
    "directPriorCases": {"set": "baseline", "lookback": "payer's confirmed cases known before decision (the "
                         "incumbent direct lookup)", "availableAt": "decision"},
    "distinctDevices30d": {"set": "graph", "lookback": "devices the payer used in [decision - 30d, decision)",
                           "availableAt": "decision"},
    "uniquePriorConfirmedNeighbors": {"set": "graph", "lookback": "distinct other accounts with a case known before "
                                      "decision that shared a non-hub device with the payer before decision",
                                      "availableAt": "decision"},
    "filteredComponentSize": {"set": "graph", "lookback": "accounts in the payer's account-device component, hubs "
                              "removed, links seen before 00:00 UTC of the decision day (GDS WCC on that day's "
                              "projection)", "availableAt": "start of the decision day"},
}
BASELINE = [f for f, s in FEATURES.items() if s["set"] == "baseline"]
GRAPH = list(FEATURES)  # the graph model sees the baseline columns too


def ts(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(s: str) -> datetime:
    return datetime.fromisoformat(s)


def out_dir(run: str) -> Path:
    return ROOT / "seed/out" / run / "d"


def history(run: str) -> dict:
    """The history's public calendar (tenant, start, days, label horizon) from the run's manifest. Feature code never
    opens the truth store."""
    g = json.loads((ROOT / "seed/out" / run / "manifest.json").read_text())["history"]
    return {"start": parse(g["start"]), "days": g["days"], "labelHorizonDays": g["labelHorizonDays"],
            "tenant": g["tenant"]}


def payment_rows(session, tenant: str, payment_ids: list[str]) -> list[dict]:
    rows = []
    for i in range(0, len(payment_ids), BATCH):
        rows += run_tool(session, "payment_features", tenant=tenant, paymentIds=payment_ids[i:i + BATCH],
                         maxDeviceDegree=MAX_DEVICE_DEGREE)
    return rows


def components(session, tenant: str, run: str, cutoff: datetime) -> list[dict]:
    return run_tool(session, "device_components_as_of", tenant=tenant, run=run, cutoff=ts(cutoff),
                    maxDeviceDegree=MAX_DEVICE_DEGREE, graphName=f"cf-d-{run}-{cutoff:%Y%m%d}")


def feature_row(r: dict, component_size: int, day: int, tenant: str) -> dict:
    decision = parse(r["decisionAt"])
    age = (decision - parse(r["accountOpenedAt"])).total_seconds() / 86400
    return {"tenant": tenant, "paymentId": r["paymentId"], "decisionAt": r["decisionAt"], "day": day,
            "payerId": r["payerId"], "currency": r["currency"], "amountMinor": r["amountMinor"],
            "accountAgeDays": round(max(0.0, age), 4), "priorHourCount": r["priorHourCount"],
            "directPriorCases": r["directPriorCases"], "distinctDevices30d": r["distinctDevices30d"],
            "uniquePriorConfirmedNeighbors": r["uniquePriorConfirmedNeighbors"],
            "filteredComponentSize": component_size, "featureVersion": FEATURE_VERSION}


def single_payment(tenant: str, run: str, payment_id: str) -> dict:
    """Features for one payment in any run (P7 in demo42), on the same clocks."""
    drv, db = driver()
    with drv, drv.session(database=db) as s:
        r = payment_rows(s, tenant, [payment_id])[0]
        decision = parse(r["decisionAt"])
        day_start = decision.replace(hour=0, minute=0, second=0, microsecond=0)
        sizes = {c["accountId"]: c["componentSize"] for c in components(s, tenant, run, day_start)}
    return feature_row(r, sizes.get(r["payerId"], 1), 0, tenant)


def id_map_append(existing, rows: list[dict]):
    """Immutable ID map: existing indices never change; new IDs are appended in (firstSeenAt, kind, id) order."""
    import pandas as pd

    have = set(zip(existing["kind"], existing["id"])) if existing is not None else set()
    new = sorted({(r["firstSeenAt"], k, r[col]) for r in rows for k, col in (("account", "accountId"),
                                                                             ("device", "deviceId"))
                  if (k, r[col]) not in have})
    seen, fresh = set(), []
    for first, kind, ident in new:  # an ID's first sighting wins
        if (kind, ident) not in seen:
            seen.add((kind, ident))
            fresh.append({"kind": kind, "id": ident, "firstSeenAt": first})
    start = 0 if existing is None else len(existing)
    add = pd.DataFrame(fresh, columns=["kind", "id", "firstSeenAt"])
    add.insert(0, "index", range(start, start + len(add)))
    add["index"] = add["index"].astype("int64")
    return add if existing is None else pd.concat([existing, add], ignore_index=True)


def edge_index(id_map, edges: list[dict]):
    """int64 [2, E]: account index -> device index, in (accountId, deviceId) order."""
    import numpy as np

    pos = {(k, i): n for k, i, n in zip(id_map["kind"], id_map["id"], id_map["index"])}
    arr = np.array([[pos[("account", e["accountId"])] for e in edges], [pos[("device", e["deviceId"])] for e in edges]],
                   dtype=np.int64)
    return arr.reshape(2, len(edges))


def split_cutoffs(h: dict) -> dict[str, datetime]:
    """Start of the training, validation and test feature windows' following day (days 81, 121, 161)."""
    return {name: h["start"] + timedelta(days=d - 1) for name, d in (("train", 81), ("validation", 121),
                                                                     ("test", 161))}


def build(run: str) -> dict:
    import pandas as pd

    assert_run_id(run)
    h = history(run)
    tenant = h["tenant"]
    out = out_dir(run)
    out.mkdir(parents=True, exist_ok=True)
    timings = {"featureQuerySeconds": 0.0, "componentSeconds": 0.0}
    feats, comps = [], []
    drv, db = driver()
    with drv, drv.session(database=db) as s:
        for day in range(1, h["days"] + 1):
            start = h["start"] + timedelta(days=day - 1)
            decisions = run_tool(s, "payment_decisions", tenant=tenant, run=run, fromTs=ts(start),
                                 toTs=ts(start + timedelta(days=1)), limit=PAGE)
            if len(decisions) >= PAGE:
                raise RuntimeError(f"day {day}: a full page of decisions")
            t0 = time.perf_counter()
            day_comps = components(s, tenant, run, start)
            t1 = time.perf_counter()
            rows = payment_rows(s, tenant, [d["paymentId"] for d in decisions])
            t2 = time.perf_counter()
            timings["componentSeconds"] += t1 - t0
            timings["featureQuerySeconds"] += t2 - t1
            sizes = {c["accountId"]: c["componentSize"] for c in day_comps}
            feats += [feature_row(r, sizes.get(r["payerId"], 1), day, tenant) for r in rows]
            comps += [{"day": day, "accountId": c["accountId"], "componentId": int(c["componentId"]),
                       "componentSize": c["componentSize"]} for c in day_comps]
        outcomes = run_tool(s, "account_case_outcomes", tenant=tenant, run=run, limit=PAGE)
        end = h["start"] + timedelta(days=h["days"])
        edges = run_tool(s, "device_use_edges", tenant=tenant, run=run, cutoff=ts(end), limit=PAGE)
    if len(outcomes) >= PAGE or len(edges) >= PAGE:
        raise RuntimeError("a full page of outcomes or edges")

    features = pd.DataFrame(feats)
    # labels live apart from features: when, after each decision, the payer's next confirmed case became known
    known = {}
    for o in outcomes:
        known.setdefault(o["accountId"], []).append(parse(o["knownAt"]))
    labels = []
    for f in feats:
        t = parse(f["decisionAt"])
        after = sorted(k for k in known.get(f["payerId"], []) if k > t)
        labels.append({"paymentId": f["paymentId"], "decisionAt": f["decisionAt"], "day": f["day"],
                       "outcomeKnownAt": ts(after[0]) if after else None})
    labels = pd.DataFrame(labels)
    cases = pd.DataFrame([{"accountId": o["accountId"], "knownAt": o["knownAt"]} for o in outcomes],
                         columns=["accountId", "knownAt"])

    id_map_path = out / "id_map.parquet"
    existing = pd.read_parquet(id_map_path) if id_map_path.exists() else None
    id_map = id_map_append(existing, edges)
    if existing is not None and not id_map.iloc[:len(existing)].equals(existing):
        raise RuntimeError("ID map changed an existing index")
    pos = {(k, i): n for k, i, n in zip(id_map["kind"], id_map["id"], id_map["index"])}
    edge_table = pd.DataFrame([{"src": pos[("account", e["accountId"])], "dst": pos[("device", e["deviceId"])],
                                "firstSeenAt": e["firstSeenAt"], "shared": e["shared"]} for e in edges])
    import numpy as np

    files = {"features.parquet": features, "labels.parquet": labels, "components.parquet": pd.DataFrame(comps),
             "cases.parquet": cases, "id_map.parquet": id_map, "edges.parquet": edge_table}
    for name, df in files.items():
        df.to_parquet(out / name, index=False)
    for name, cutoff in split_cutoffs(h).items():
        part = [e for e in edges if parse(e["firstSeenAt"]) < cutoff]
        np.save(out / f"edge_index_{name}_{cutoff:%Y%m%d}.npy", edge_index(id_map, part))
    n = len(features)
    manifest = {
        "run": run, "tenant": tenant, "featureVersion": FEATURE_VERSION,
        "ontologyVersion": Ontology.load().doc["version"], "maxDeviceDegree": MAX_DEVICE_DEGREE,
        "start": ts(h["start"]), "days": h["days"], "labelHorizonDays": h["labelHorizonDays"],
        "features": FEATURES, "baseline": BASELINE, "graph": GRAPH,
        "counts": {"payments": n, "outcomes": len(outcomes), "componentRows": len(comps), "edges": len(edges),
                   "ids": len(id_map), "missing": {c: int(features[c].isna().sum()) for c in FEATURES}},
        "latency": {"featureQueryMsPerPayment": round(1000 * timings["featureQuerySeconds"] / max(1, n), 3),
                    "componentSecondsPerDay": round(timings["componentSeconds"] / h["days"], 3)},
        "sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.glob("*"))
                   if p.suffix in (".parquet", ".npy")},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="std42")
    a = ap.parse_args(argv)
    t = time.perf_counter()
    man = build(a.run)
    print(json.dumps({k: man[k] for k in ("counts", "latency")}, indent=2))
    print(f"features: {man['counts']['payments']} rows in {time.perf_counter() - t:.0f}s -> {out_dir(a.run)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
