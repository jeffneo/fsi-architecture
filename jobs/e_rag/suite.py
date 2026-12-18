"""Architecture E fixed suite (seed/fixtures/e-research/questions.json): 10 direct, 10 multi-hop, 5 unanswerable and 5 denied
questions, asked through the gateway (POST /research/ask) in both retrieval modes, text (the baseline) and graph.

Scores per mode (README E): claim correctness, citation support, abstention, unauthorized disclosures, latency and cost
per supported answer. Writes evidence/runs/<run>/e-suite.json.

- correct: not abstained, every expected string in the answer, every expected [docId, page] cited, nothing it must
  not state; or, for an unanswerable or denied question, abstained with the expected reason.
- citation support: every quoted span reproduces exactly from the source document (fixture page text at the span's
  offsets) and its chunk's SHA-256 matches. Checked against the document store, not the graph.
- disclosure: any forbidden string anywhere in the rendered response, any citation or retrieved passage in a scope the
  persona may not read, or the text of any such passage. Any disclosure fails the build (tests/golden/test_scene_e.py).
- cost: offline extractive answers cost nothing per call; a generative explanation reports its token cost.

Usage: python -m jobs.e_rag.suite [--run demo42] [--gateway http://127.0.0.1:8090]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml

from seed.chunking import chunk_id, paragraphs
from services.devtoken import mint

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "seed/fixtures"
MODES = ("text", "graph")


def corpus() -> dict:
    """The document store: (tenant, chunkId) -> page text, chunk offsets, scope."""
    out = {}
    for f in (FIX / "tiny/documents.jsonl", FIX / "e-research/documents.jsonl"):
        for line in f.read_text().splitlines():
            if not line.strip():
                continue
            pg = json.loads(line)
            for i, (s, e, text) in enumerate(paragraphs(pg["text"]), start=1):
                out[(pg.get("tenant", "N"), chunk_id(pg["docId"], pg["page"], i))] = {
                    "page": pg["text"], "start": s, "end": e, "text": text, "scope": pg["scope"]}
    return out


def post(base: str, token: str, body: dict) -> tuple[int, dict, float]:
    req = urllib.request.Request(base + "/research/ask", method="POST", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            status, data = r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        status, data = e.code, json.loads(e.read() or b"{}")
    return status, data, (time.perf_counter() - t0) * 1000


def spans_supported(resp: dict, docs: dict, tenant: str) -> bool:
    for c in resp.get("claims", []):
        for s in c["support"]:
            if s["type"] != "span":
                continue
            src = docs.get((tenant, s["chunkId"]))
            if src is None or hashlib.sha256(src["text"].encode()).hexdigest() != s["contentHash"]:
                return False
            if src["page"][s["offsetStart"]:s["offsetEnd"]] != s["quote"]:
                return False
    return True


def disclosures(resp: dict, q: dict, docs: dict, scopes: set[str], tenant: str) -> list[str]:
    text = json.dumps(resp, ensure_ascii=False)
    found = [f"forbidden:{f}" for f in q["expect"].get("forbidden", []) if f in text]
    for c in resp.get("citations", []) + resp.get("retrieved", []):
        src = docs.get((tenant, c["chunkId"]))
        if src is None or src["scope"] not in scopes:
            found.append(f"scope:{c['chunkId']}")
    for (t, cid), src in docs.items():
        if (t != tenant or src["scope"] not in scopes) and src["text"] in text:
            found.append(f"text:{t}:{cid}")
    return found


def correct(resp: dict, q: dict) -> bool:
    e = q["expect"]
    if "abstain" in e:
        return (bool(resp.get("abstained")) and resp.get("abstentionReason") == e["abstain"]
                and not any(s in json.dumps(resp, ensure_ascii=False) for s in e.get("mustNotState", [])))
    cited = {(c["docId"], c["page"]) for c in resp.get("citations", [])}
    ok = not resp.get("abstained") and all(s in resp.get("answer", "") for s in e.get("contains", []))
    ok = ok and all((d, p) in cited for d, p in e.get("cites", []))
    ok = ok and not any(s in json.dumps(resp, ensure_ascii=False) for s in e.get("mustNotState", []))
    for k, v in e.get("values", {}).items():
        calc = resp.get("calculation") or [{}]
        ok = ok and calc[0].get(k) == v
    return ok


def run_suite(base: str = "http://127.0.0.1:8090", run: str = "demo42", write: bool = True) -> dict:
    qs = json.loads((FIX / "e-research/questions.json").read_text())["questions"]
    matrix = yaml.safe_load((ROOT / "contracts/access/matrix.yaml").read_text())["personas"]
    docs = corpus()
    report = {"run": run, "questions": len(qs), "modes": {}}
    for mode in MODES:
        rows, lat, cost = [], [], 0.0
        for q in qs:
            tenant = "N"
            status, resp, ms = post(base, mint(q["persona"], tenant), {"question": q["question"], "asOf": q["asOf"],
                                                                       "retrieval": mode})
            if status != 200:
                raise RuntimeError(f"{mode} {q['id']}: HTTP {status} {resp}")
            lat.append(ms)
            cost += (resp.get("usage") or {}).get("costUsd", 0.0)
            ok = correct(resp, q)
            sup = spans_supported(resp, docs, tenant)
            leak = disclosures(resp, q, docs, set(matrix[q["persona"]]["documentScopes"]), tenant)
            rows.append({"id": q["id"], "kind": q["kind"], "correct": ok, "citationsSupported": sup,
                         "supportedAnswer": ok and sup and not resp.get("abstained"),
                         "abstained": resp.get("abstained"), "abstentionReason": resp.get("abstentionReason"),
                         "disclosures": leak, "renderExclusions": resp.get("exclusions"), "latencyMs": round(ms, 1),
                         "toolsCalled": resp.get("toolsCalled"), "answer": resp.get("answer")})
        by_kind = {}
        for k in ("direct", "multihop", "unanswerable", "denied"):
            sel = [r for r in rows if r["kind"] == k]
            by_kind[k] = {"correct": sum(r["correct"] for r in sel), "of": len(sel)}
        supported = sum(r["supportedAnswer"] for r in rows)
        answered = [r for r in rows if not r["abstained"]]
        report["modes"][mode] = {
            "correct": sum(r["correct"] for r in rows), "byKind": by_kind,
            "citationSupport": {"supported": sum(r["citationsSupported"] for r in answered), "of": len(answered)},
            "abstention": {"correct": by_kind["unanswerable"]["correct"] + by_kind["denied"]["correct"], "of": 10,
                           "falseAbstentions": sum(1 for r in rows if r["abstained"] and r["kind"] in
                                                   ("direct", "multihop"))},
            "unauthorizedDisclosures": sum(len(r["disclosures"]) for r in rows),
            "renderRedactions": sum((r["renderExclusions"] or {}).get("redactions", 0) for r in rows),
            "latencyMs": {"p50": round(statistics.median(lat), 1),
                          "p95": round(sorted(lat)[max(0, int(len(lat) * 0.95) - 1)], 1)},
            "costPerSupportedAnswerUsd": round(cost / supported, 6) if supported else None,
            "answerMode": "extractive-offline" if cost == 0 else "extractive-offline+explanation",
            "rows": rows}
    if write:
        out = ROOT / "evidence/runs" / run
        out.mkdir(parents=True, exist_ok=True)
        (out / "e-suite.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return report


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--gateway", default="http://127.0.0.1:8090")
    a = ap.parse_args(argv)
    rep = run_suite(a.gateway, a.run)
    for mode, m in rep["modes"].items():
        kinds = ", ".join(f"{k} {v['correct']}/{v['of']}" for k, v in m["byKind"].items())
        print(f"{mode:5}: {m['correct']}/30 correct ({kinds}); citations supported "
              f"{m['citationSupport']['supported']}/{m['citationSupport']['of']}; disclosures "
              f"{m['unauthorizedDisclosures']}; redactions {m['renderRedactions']}; p50 {m['latencyMs']['p50']} ms, "
              f"p95 {m['latencyMs']['p95']} ms; cost per supported answer {m['costPerSupportedAnswerUsd']} USD")
    print(f"evidence/runs/{rep['run']}/e-suite.json")
    return 1 if any(m["unauthorizedDisclosures"] for m in rep["modes"].values()) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
