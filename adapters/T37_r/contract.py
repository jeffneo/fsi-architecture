"""T37 R: an approved graph feature extract in Parquet (policy, site, exposure, group) for actuarial models (README T37).

Source: a Parquet file written for R: policyId, siteId (strings), exposureMinor (integer minor units), group (the shared
provider or infrastructure an insured site depends on) and region, both dictionary-encoded so they arrive in R as
factors with their levels in dictionary order. Read with pyarrow.

Normalized: one record per accepted row (policyId, siteId, exposureMinor, group, region).
Effect: none (operational). The core ontology has no policy or site; the extract feeds the catastrophe model.

Outcome: exposure by shared group (sites, policies, regions), by region, and the groups whose sites span several regions:
the shared providers that escape geographic aggregation (README design question). The README acceptance check ("Check missing
IDs and factor encoding on round trip") is made concrete: rows missing a policy or site ID are rejected with their row
number, a missing group is kept as unassigned exposure (never dropped), and each factor's levels are reported in
dictionary order with unused levels and levels that collide after trimming and case folding (in R they would be
separate factor levels and split one provider's accumulation).

Live: a real R (rocker/r-ver 4.6.2, arrow from a dated Posit Package Manager snapshot) reads the happy extract into a
data.frame (factors from the dictionaries), aggregates exposure by group itself, and writes the data.frame back to
Parquet; the adapter reads what R wrote and must give expected/happy.json again, and R's own sums must agree.
"""

from __future__ import annotations

import io

import pyarrow as pa
import pyarrow.parquet as pq

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

R_VERSION = "4.6.2"
FACTORS = ("group", "region")


def _levels(col: pa.ChunkedArray) -> list[str]:
    if pa.types.is_dictionary(col.type):
        return col.combine_chunks().dictionary.to_pylist() if col.num_chunks else []
    seen = []
    for v in col.to_pylist():  # a plain string column (no factor): levels in first-seen order
        if v is not None and v not in seen:
            seen.append(v)
    return seen


def parse(raw: bytes) -> tuple[list[dict], list[dict], dict]:
    t = pq.read_table(io.BytesIO(raw))
    levels = {f: _levels(t.column(f)) for f in FACTORS}
    rows = t.select(["policyId", "siteId", "exposureMinor", *FACTORS]).to_pylist()
    accepted, rejected = [], []
    for i, r in enumerate(rows):
        missing = [k for k in ("policyId", "siteId") if not r[k]]
        if missing:
            rejected.append({"row": i, "policyId": r["policyId"], "siteId": r["siteId"],
                             "reason": "missing " + ", ".join(missing)})
            continue
        accepted.append({"policyId": r["policyId"], "siteId": r["siteId"], "exposureMinor": int(r["exposureMinor"]),
                         "group": r["group"], "region": r["region"]})
    accepted.sort(key=lambda r: (r["policyId"], r["siteId"]))
    return accepted, rejected, {"rows": len(rows), "levels": levels}


def _collisions(levels: list[str]) -> list[list[str]]:
    by: dict[str, list[str]] = {}
    for v in levels:
        by.setdefault(v.strip().casefold(), []).append(v)
    return sorted(sorted(v) for v in by.values() if len(v) > 1)


def summarize(accepted: list[dict], rejected: list[dict], meta: dict) -> dict:
    groups: dict[str, dict] = {}
    regions: dict[str, int] = {}
    unassigned = 0
    for r in accepted:
        if r["region"] is not None:
            regions[r["region"]] = regions.get(r["region"], 0) + r["exposureMinor"]
        if r["group"] is None:
            unassigned += r["exposureMinor"]
            continue
        g = groups.setdefault(r["group"], {"sites": set(), "policies": set(), "exposureMinor": 0, "regions": set()})
        g["sites"].add(r["siteId"])
        g["policies"].add(r["policyId"])
        g["exposureMinor"] += r["exposureMinor"]
        if r["region"] is not None:
            g["regions"].add(r["region"])
    by_group = [{"group": k, "sites": len(v["sites"]), "policies": len(v["policies"]),
                 "exposureMinor": v["exposureMinor"], "regions": sorted(v["regions"])} for k, v in sorted(groups.items())]
    used = {f: {r[f] for r in accepted} for f in FACTORS}
    return {"rows": meta["rows"], "accepted": len(accepted), "rejected": rejected, "levels": meta["levels"],
            "unusedLevels": {f: [x for x in meta["levels"][f] if x not in used[f]] for f in FACTORS},
            "levelCollisions": {f: _collisions(meta["levels"][f]) for f in FACTORS},
            "byGroup": by_group, "unassignedExposureMinor": unassigned,
            "crossRegionGroups": [g["group"] for g in by_group if len(g["regions"]) > 1],
            "byRegion": [{"region": k, "exposureMinor": v} for k, v in sorted(regions.items())]}


def exchange(raw: bytes, case: str) -> Exchange:
    accepted, rejected, meta = parse(raw)
    return Exchange(normalized=accepted, effect=None, outcome=summarize(accepted, rejected, meta))


def live_check(env) -> LiveResult:
    out = env.adapter_dir / "live/out/roundtrip.parquet"
    out.unlink(missing_ok=True)
    stdout = env.exec("r", "Rscript", "/work/roundtrip.R", timeout=180)
    lines = dict(line.split("=", 1) for line in stdout.splitlines() if "=" in line)
    raw = out.read_bytes()
    ex = exchange(raw, "happy")
    r_sums = {k[len("sum:"):]: int(float(v)) for k, v in lines.items() if k.startswith("sum:")}
    ours = {g["group"]: g["exposureMinor"] for g in ex.outcome["byGroup"]}
    if r_sums != ours:
        raise RuntimeError(f"R's own sums by group {r_sums} != the adapter's {ours}")
    return LiveResult(version=lines.get("r", "unknown"), exchange=ex,
                      detail={"arrow": lines.get("arrow"), "rClasses": lines.get("classes"),
                              "rLevels": lines.get("levels"), "rSumsByGroup": r_sums,
                              "writtenSchema": str(pq.read_schema(io.BytesIO(raw))).splitlines()[:5]})


CONTRACT = Contract(
    id="T37",
    source_format="Apache Parquet extract (pyarrow / R arrow): policyId, siteId, exposureMinor int, group and region "
                  "dictionary-encoded (R factors)",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.parquet",
                "Five insured sites: the T37-PORT-A provider carries 230000 across two regions, so it escapes "
                "geographic aggregation; T37-GRID-B stays in one region."),
           Case("edge", "fixtures/edge.parquet",
                "README acceptance: a row without a site ID and a row without a policy ID are rejected with their "
                "row numbers; a row without a group is kept as unassigned exposure; the group factor has an unused "
                "level and a level that differs only by a trailing space, both reported instead of silently "
                "splitting or merging an accumulation. The R side of the round trip is the live check.")],
    exchange=exchange,
    live=Live(kind="service", version=R_VERSION, check=live_check, compose="live/compose.yml",
              note="rocker/r-ver:4.6.2 with arrow 26.0.1.1 from P3M snapshot 2026-12-01: read_parquet → data.frame "
                   "(factors) → aggregate → write_parquet; the adapter reads R's file"),
    activation="Publish the approved extract to the actuarial share as Parquet; in R, arrow::read_parquet keeps "
               "the dictionaries as factors. Run the adapter on every extract (and on what R writes back) to check "
               "IDs and factor levels before the model run.",
    upstream=f"R {R_VERSION}; Apache Arrow 26 (pyarrow 26.0.1, R arrow 26.0.1.1)",
    license="GPL-2.0-or-later (R); Apache-2.0 (Arrow)",
)
