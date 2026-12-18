"""T38 SciPy: validated guarantee edges as a CSR matrix → guarantor distress scenarios (README T38).

Source: a Matrix Market coordinate file (scipy.io.mmread / mmwrite), the sparse interchange format SciPy reads and
writes. Row i is a borrower, column j a guarantor, entry (i, j) the guarantee's cap in minor units. Header comments name
the rows and columns and carry each borrower's drawn exposure and each guarantor's capacity.

Normalized: one record per accepted entry (borrower, guarantor, capMinor, exposureMinor, capacityMinor).
Effect: none (operational). The core ontology has no guarantee relationship; the result is a scenario table for the
credit analyst, not a graph fact.

The optimization (README "Enforce caps and validate solutions against independent small examples"): the support a
guarantor can give is bounded three ways, by the guarantee's cap, by the borrower's drawn exposure and by the
guarantor's capacity. The covered amount is the optimum of a linear program (scipy.optimize.linprog, HiGHS) over the
CSR matrix. Every optimum is checked against an independent method, an integer maximum flow
(scipy.sparse.csgraph.maximum_flow) on the same network; a disagreement is reported, never hidden. Each guarantor is
then put into distress (capacity 0) in turn, and the loss increase ranks which support assumptions drive losses.
Entries are rejected, not summed, when a (borrower, guarantor) pair repeats (CSR conversion would silently add the
caps) or a cap is negative. Only totals are reported: the per-borrower split of an optimum is not unique.
"""

from __future__ import annotations

import io

import numpy as np
import scipy
from scipy.optimize import linprog
from scipy.sparse import csr_array
from scipy.sparse.csgraph import maximum_flow

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

SCIPY_VERSION = "1.18.1"


def _header(text: str) -> dict:
    h = {}
    for line in text.splitlines():
        if line.startswith("%") and not line.startswith("%%") and ":" in line:
            k, _, v = line[1:].partition(":")
            if k.strip() in ("rows", "cols", "exposureMinor", "capacityMinor"):
                h[k.strip()] = v.split()
    return h


def parse(raw: bytes) -> tuple[list[dict], list[dict], dict]:
    """Matrix Market → (accepted entries, rejected entries, header). Duplicates and negative caps are rejected."""
    from scipy.io import mmread

    h = _header(raw.decode())
    rows, cols = h["rows"], h["cols"]
    exposure = dict(zip(rows, map(int, h["exposureMinor"]), strict=True))
    capacity = dict(zip(cols, map(int, h["capacityMinor"]), strict=True))
    m = mmread(io.BytesIO(raw), spmatrix=False)
    if m.shape != (len(rows), len(cols)):
        raise ValueError(f"matrix shape {m.shape} != header {len(rows)} x {len(cols)}")
    accepted, rejected, seen = [], [], set()
    for i, j, v in zip(m.coords[0].tolist(), m.coords[1].tolist(), m.data.tolist(), strict=True):
        b, g = rows[i], cols[j]
        rec = {"borrower": b, "guarantor": g, "capMinor": int(v)}
        if (b, g) in seen:
            rejected.append({**rec, "reason": "duplicate guarantee entry: CSR conversion would add the caps"})
        elif v < 0:
            rejected.append({**rec, "reason": "negative cap"})
        else:
            seen.add((b, g))
            accepted.append({**rec, "exposureMinor": exposure[b], "capacityMinor": capacity[g]})
    key = lambda r: (r["borrower"], r["guarantor"], r["capMinor"])
    return sorted(accepted, key=key), sorted(rejected, key=key), {"rows": rows, "cols": cols,
                                                                 "exposure": exposure, "capacity": capacity}


def csr(entries: list[dict], rows: list[str], cols: list[str]) -> csr_array:
    ri, ci = {r: k for k, r in enumerate(rows)}, {c: k for k, c in enumerate(cols)}
    return csr_array((np.array([e["capMinor"] for e in entries], dtype=np.int64),
                      ([ri[e["borrower"]] for e in entries], [ci[e["guarantor"]] for e in entries])),
                     shape=(len(rows), len(cols)))


def covered_lp(caps: csr_array, exposure: list[int], capacity: list[int]) -> int:
    """max sum(x) s.t. 0 <= x_e <= cap_e, per-borrower sum <= exposure, per-guarantor sum <= capacity (HiGHS)."""
    coo = caps.tocoo()
    n = coo.nnz
    if n == 0:
        return 0
    a_b = csr_array((np.ones(n), (coo.coords[0], np.arange(n))), shape=(caps.shape[0], n))
    a_g = csr_array((np.ones(n), (coo.coords[1], np.arange(n))), shape=(caps.shape[1], n))
    from scipy.sparse import vstack
    res = linprog(-np.ones(n), A_ub=vstack([a_b, a_g]).tocsr(), b_ub=np.array(exposure + capacity, dtype=float),
                  bounds=list(zip([0] * n, coo.data.astype(float), strict=True)), method="highs")
    if res.status != 0:
        raise RuntimeError(f"linprog failed: {res.message}")
    return round(-res.fun)


def covered_flow(caps: csr_array, exposure: list[int], capacity: list[int]) -> int:
    """The independent check: integer max flow source → borrower → guarantor → sink."""
    nb, ng = caps.shape
    src, sink = 0, 1 + nb + ng
    coo = caps.tocoo()
    u = [src] * nb + (1 + coo.coords[0]).tolist() + [1 + nb + j for j in range(ng)]
    v = [1 + i for i in range(nb)] + (1 + nb + coo.coords[1]).tolist() + [sink] * ng
    w = list(exposure) + coo.data.tolist() + list(capacity)
    g = csr_array((np.array(w, dtype=np.int32), (u, v)), shape=(sink + 1, sink + 1))
    return int(maximum_flow(g, src, sink).flow_value)


def scenarios(entries: list[dict], hdr: dict) -> dict:
    rows, cols = hdr["rows"], hdr["cols"]
    caps = csr(entries, rows, cols)
    exposure = [hdr["exposure"][r] for r in rows]
    total = sum(exposure)
    checks = []

    def solve(capacity: list[int], name: str) -> int:
        lp, flow = covered_lp(caps, exposure, capacity), covered_flow(caps, exposure, capacity)
        checks.append({"scenario": name, "lpMinor": lp, "maxFlowMinor": flow, "agree": lp == flow})
        return lp

    base = solve([hdr["capacity"][c] for c in cols], "none")
    out = []
    for c in cols:
        cov = solve([0 if x == c else hdr["capacity"][x] for x in cols], c)
        out.append({"distressed": c, "coveredMinor": cov, "uncoveredMinor": total - cov,
                    "lossIncreaseMinor": base - cov})
    out.sort(key=lambda s: (-s["lossIncreaseMinor"], s["distressed"]))
    clipped = sorted(({"borrower": e["borrower"], "guarantor": e["guarantor"], "capMinor": e["capMinor"],
                       "exposureMinor": e["exposureMinor"]} for e in entries if e["capMinor"] > e["exposureMinor"]),
                     key=lambda r: (r["borrower"], r["guarantor"]))
    return {"exposureMinor": total, "baseline": {"coveredMinor": base, "uncoveredMinor": total - base},
            "distress": out, "capsAboveExposure": clipped,
            "validated": all(k["agree"] for k in checks), "checks": checks}


def exchange(raw: bytes, case: str) -> Exchange:
    accepted, rejected, hdr = parse(raw)
    outcome = {"accepted": len(accepted), "rejected": rejected, **scenarios(accepted, hdr)}
    return Exchange(normalized=accepted, effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    """The pinned SciPy in-process: the happy matrix goes through CSR (save_npz / load_npz) and back out through
    mmwrite, the way an analyst's notebook would exchange it; the adapter runs on what SciPy wrote."""
    from scipy.io import mmwrite
    from scipy.sparse import load_npz, save_npz

    raw = (env.adapter_dir / "fixtures/happy.mtx").read_bytes()
    accepted, _, hdr = parse(raw)
    buf = io.BytesIO()
    save_npz(buf, csr(accepted, hdr["rows"], hdr["cols"]).tocsr(), compressed=True)
    buf.seek(0)
    back = load_npz(buf).tocoo()
    comment = "\n".join([f" rows: {' '.join(hdr['rows'])}", f" cols: {' '.join(hdr['cols'])}",
                         f" exposureMinor: {' '.join(str(hdr['exposure'][r]) for r in hdr['rows'])}",
                         f" capacityMinor: {' '.join(str(hdr['capacity'][c]) for c in hdr['cols'])}"])
    out = io.BytesIO()
    mmwrite(out, back, comment=comment, field="integer")
    written = out.getvalue()
    return LiveResult(version=scipy.__version__, exchange=exchange(written, "happy"),
                      detail={"csrNnz": int(back.nnz), "mmwriteBytes": len(written)})


CONTRACT = Contract(
    id="T38",
    source_format="Matrix Market coordinate integer matrix (scipy.io.mmread/mmwrite): borrower x guarantor caps, "
                  "with row/column names, exposures and capacities in header comments",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.mtx",
                "Four guarantees, two guarantors with limited capacity: 850000 of 1000000 covered; distress of "
                "T38-G1 adds 600000 of loss, T38-G2 250000. LP optimum equals the independent max flow."),
           Case("edge", "fixtures/edge.mtx",
                "README acceptance: caps enforced (a cap above exposure covers at most the exposure; a repeated "
                "guarantee is rejected rather than summed by CSR conversion; a negative cap is rejected) and the "
                "solution validated against an independent small example (one guarantor of capacity 400000 for "
                "800000 drawn: 400000 covered, by hand) and an independent max-flow solver.")],
    exchange=exchange,
    live=Live(kind="library", version=SCIPY_VERSION, check=live_check,
              note="SciPy in-process: CSR save_npz/load_npz and mmwrite round trip, then linprog (HiGHS) and "
                   "csgraph.maximum_flow"),
    activation="Export validated guarantee edges (borrower, guarantor, cap) from the graph to Matrix Market or "
               "npz with the borrower exposures and guarantor capacities, and run the adapter; the scenario table "
               "goes to the credit analyst. Guarantees stay separate from drawn amounts.",
    upstream=f"SciPy {SCIPY_VERSION}",
    license="BSD-3-Clause",
)
