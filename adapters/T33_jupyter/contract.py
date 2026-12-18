"""T33 Jupyter: a research notebook → a reproducibility manifest with sensitive outputs cleared (README T33).

Source: an .ipynb file (nbformat 4). The notebook's metadata "connected_finance" carries the pin the README asks for:
the cutoff, the database snapshot (run, snapshot ID, ontology version) and the canonical tool calls the notebook made,
each with its parameters. The adapter reads the notebook with nbformat and never executes it.

Normalized: one record per code cell: notebook, cell index, cutoff, snapshot ID, SHA-256 of the source and of the
outputs (null once cleared) and why a cell was cleared.
Effect: none (operational). The manifest goes beside the notebook; nothing is written to the graph.

README acceptance ("Clear sensitive outputs and pin the database snapshot for reproducibility"):
- an output is cleared when the cell is tagged "sensitive" or its text names an object of a label the research persona
  may not read: the access matrix's redaction patterns for Account, Case, Device and Payment IDs
  (contracts/access/matrix.yaml, copied here so the exchange stays pure);
- each query gets a hash of its canonical JSON (tool and parameters), so a reviewer can rerun exactly that call;
- the notebook is reproducible only if it pins a cutoff and a snapshot, every query's asOf is at or before the cutoff
  (no hindsight), and no cell writes to the graph (read-only notebooks).

Live: the happy notebook, with its outputs stripped, is executed in-process by nbclient (python3 kernel, ipykernel);
the adapter runs on the executed notebook and must give expected/happy.json again, output hashes included.
"""

from __future__ import annotations

import hashlib
import json
import re

import nbformat

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

NBCLIENT_VERSION = "0.11.0"
REDACT = {  # contracts/access/matrix.yaml, redactions
    "Account": r"\b(?:[A-Z0-9]+-)?A\d+\b",
    "Case": r"\b(?:[A-Z0-9]+-)?K\d+\b",
    "Device": r"\b(?:[A-Z0-9]+-)?D\d+\b|\bPUBLIC\b",
    "Payment": r"\b(?:[A-Z0-9]+-)?[EP]\d+\b",
}
WRITES = re.compile(r"execute_write|\b(?:CREATE|MERGE|DELETE|DETACH|SET|REMOVE)\b")


def _sha(v) -> str:
    data = v if isinstance(v, bytes) else json.dumps(v, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def _text(v) -> str:
    return "".join(v) if isinstance(v, list) else (v or "")


def _outputs(cell) -> list[dict]:
    out = []
    for o in cell.get("outputs", []):
        t = o["output_type"]
        if t == "stream":
            out.append({"type": t, "name": o["name"], "text": _text(o["text"])})
        elif t in ("execute_result", "display_data"):
            out.append({"type": t, "text": _text(o.get("data", {}).get("text/plain"))})
        elif t == "error":
            out.append({"type": t, "ename": o["ename"], "evalue": o["evalue"]})
    return out


def query_hash(q: dict) -> str:
    return _sha({"tool": q["tool"], "params": q["params"]})


def exchange(raw: bytes, case: str) -> Exchange:
    nb = nbformat.reads(raw.decode(), as_version=4)
    meta = nb.metadata.get("connected_finance", {})
    nb_id = meta.get("notebookId", "T33-unknown")
    cutoff = meta.get("cutoff")
    snap = meta.get("snapshot") or {}
    problems, cleared, records = [], [], []
    if not cutoff:
        problems.append("no cutoff pinned")
    if not snap.get("snapshotId"):
        problems.append("no database snapshot pinned")
    for i, cell in enumerate(nb.cells):
        if cell.cell_type != "code":
            continue
        src = _text(cell.source)
        outs = _outputs(cell)
        why = None
        if "sensitive" in cell.get("metadata", {}).get("tags", []):
            why = "tag:sensitive"
        else:
            text = json.dumps(outs)
            hit = sorted(lbl for lbl, pat in REDACT.items() if re.search(pat, text))
            if hit:
                why = "pattern:" + ",".join(hit)
        if why:
            cleared.append({"cell": i, "because": why, "outputs": len(outs)})
        w = WRITES.search(src)
        if w:
            problems.append(f"cell {i} writes to the graph ({w.group(0)}): notebooks are read-only")
        records.append({"notebook": nb_id, "cell": i, "cutoff": cutoff, "snapshotId": snap.get("snapshotId"),
                        "sourceSha256": _sha(src.encode()), "outputSha256": None if why else _sha(outs),
                        "cleared": bool(why), "clearedBecause": why})
    queries = []
    for q in sorted(meta.get("queries", []), key=lambda q: q["id"]):
        as_of = q["params"].get("asOf")
        if cutoff and as_of and as_of > cutoff:
            problems.append(f"{q['id']}: asOf {as_of} is after the cutoff {cutoff} (hindsight)")
        queries.append({"id": q["id"], "tool": q["tool"], "asOf": as_of, "queryHash": query_hash(q)})
    outcome = {"notebook": nb_id, "cutoff": cutoff, "snapshot": snap, "queries": queries,
               "codeCells": len(records), "clearedCells": cleared, "problems": problems,
               "reproducible": not problems}
    return Exchange(normalized=records, effect=None, outcome=outcome)


def strip(raw: bytes) -> str:
    nb = nbformat.reads(raw.decode(), as_version=4)
    for c in nb.cells:
        if c.cell_type == "code":
            c.outputs, c.execution_count = [], None
    return nbformat.writes(nb)


def live_check(env) -> LiveResult:
    import nbclient

    nb = nbformat.reads(strip((env.adapter_dir / "fixtures/happy.ipynb").read_bytes()), as_version=4)
    nbclient.NotebookClient(nb, timeout=120, kernel_name="python3", allow_errors=False).execute()
    executed = nbformat.writes(nb).encode()
    return LiveResult(version=nbclient.__version__, exchange=exchange(executed, "happy"),
                      detail={"kernel": nb.metadata.get("kernelspec", {}).get("name"),
                              "language": nb.metadata.get("language_info", {}).get("version")})


CONTRACT = Contract(
    id="T33",
    source_format="Jupyter notebook (.ipynb, nbformat 4) with a connected_finance metadata block: cutoff, snapshot "
                  "pin and the canonical tool calls with parameters",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.ipynb",
                "A read-only look-through notebook pinned to cutoff 2026-06-01T12:00Z and snapshot T33-H1: per-cell "
                "source and output hashes plus a query hash let a reviewer reproduce it next quarter."),
           Case("edge", "fixtures/edge.ipynb",
                "README acceptance: sensitive outputs cleared (one by the access matrix's Account/Case patterns, one "
                "by a 'sensitive' tag); the snapshot pin is kept, and the notebook is refused as not reproducible "
                "because one query asks after the cutoff and one cell would write to the graph. Whether the "
                "pinned snapshot is still retained in the database next quarter is a deployment check.")],
    exchange=exchange,
    live=Live(kind="library", version=NBCLIENT_VERSION, check=live_check,
              note="nbclient executes the happy notebook (outputs stripped) on an in-venv ipykernel python3 kernel"),
    activation="Run the adapter on notebooks before they are shared (a pre-commit hook or the notebook server's "
               "save hook); publish the cleared notebook with its manifest. Notebooks read the graph only through "
               "canonical tools with a pinned asOf and snapshot.",
    upstream=f"nbformat 4 (nbformat 5.11.1), nbclient {NBCLIENT_VERSION}, ipykernel 7.4.0",
    license="BSD-3-Clause",
)
