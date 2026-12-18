"""T30 OpenTelemetry: OTLP spans → dated service dependency edges (README T30).

Source: OTLP/JSON ExportTraceServiceRequest (the collector's file exporter and the OTLP/HTTP JSON encoding).
Normalized: one record per CLIENT span: service, peer, traceId, durationMs, day. Nothing else from the span is kept:
attributes such as db.statement or url.full carry raw query parameters and account IDs (README acceptance check), so
the adapter reads only service.name, peer.service / server.address and the timestamps, and counts what it dropped.
Effect (operations bundle): Application nodes for both ends and one CALLS relationship per (service, peer, day) with
spanCount, p99Ms and evidence "trace". Sampling (README: "Sampling can hide rare dependencies"): a span's W3C
tracestate "ot=th:<hex>" threshold gives its sampling probability; edges seen fewer than 3 times under sampling are
reported in the outcome as possibly incomplete, never silently dropped.

Live: the happy fixture goes through a real OpenTelemetry Collector (contrib 0.167.0): OTLP/HTTP in, file exporter out;
the adapter reads the collector's output file and must produce the same records and effect.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t30"
TENANT = "N"
KEEP = {"service.name", "peer.service", "server.address"}  # the only attributes read; everything else is dropped
RARE = 3


def _attrs(items: list[dict]) -> dict:
    out = {}
    for a in items or []:
        v = a.get("value", {})
        out[a["key"]] = next(iter(v.values()), None) if v else None
    return out


def _probability(trace_state: str) -> float:
    """W3C tracestate 'ot=th:<hex>' (OpenTelemetry sampling threshold): rejection threshold over 2^56."""
    for member in (trace_state or "").split(","):
        k, _, v = member.strip().partition("=")
        if k == "ot":
            for field in v.split(";"):
                fk, _, fv = field.partition(":")
                if fk == "th" and fv:
                    t = int(fv.ljust(14, "0"), 16)
                    return 1 - t / 2**56
    return 1.0


def parse(raw: bytes) -> tuple[list[dict], dict]:
    """OTLP/JSON (one request, or JSON lines of requests as the file exporter writes) → normalized spans."""
    text = raw.decode()
    docs = [json.loads(line) for line in text.splitlines() if line.strip()] if "\n{" in text.strip() else [json.loads(text)]
    spans, dropped, probs = [], 0, {}
    for doc in docs:
        for rs in doc.get("resourceSpans", []):
            service = _attrs(rs.get("resource", {}).get("attributes", [])).get("service.name")
            for ss in rs.get("scopeSpans", []):
                for sp in ss.get("spans", []):
                    if sp.get("kind") not in (3, "SPAN_KIND_CLIENT"):
                        continue
                    a = _attrs(sp.get("attributes", []))
                    dropped += sum(1 for k in a if k not in KEEP)
                    peer = a.get("peer.service") or a.get("server.address")
                    if not service or not peer:
                        continue
                    start, end = int(sp["startTimeUnixNano"]), int(sp["endTimeUnixNano"])
                    day = datetime.fromtimestamp(start / 1e9, UTC).date().isoformat()
                    rec = {"service": service, "peer": peer, "traceId": sp["traceId"],
                           "durationMs": round((end - start) / 1e6, 3), "day": day,
                           "endedAt": datetime.fromtimestamp(end / 1e9, UTC).isoformat().replace("+00:00", "Z")}
                    spans.append(rec)
                    probs[(service, peer, day, sp["traceId"], sp.get("spanId"))] = _probability(sp.get("traceState", ""))
    spans.sort(key=lambda r: (r["service"], r["peer"], r["day"], r["traceId"], r["durationMs"]))
    return spans, {"droppedAttributes": dropped, "probabilities": probs}


def _p99(values: list[float]) -> float:
    v = sorted(values)
    return v[max(0, math.ceil(0.99 * len(v)) - 1)]


def aggregate(spans: list[dict], probs: dict) -> tuple[Effect, dict]:
    edges: dict[tuple, list[dict]] = {}
    for s in spans:
        edges.setdefault((s["service"], s["peer"], s["day"]), []).append(s)
    eff = Effect()
    apps = sorted({s["service"] for s in spans} | {s["peer"] for s in spans})
    first_seen = min((s["day"] for s in spans), default=None)
    for a in apps:
        eff.nodes.append(node("Application", {"tenant": TENANT, "id": a}, name=a, source="otlp", sourceId=a,
                              version=1, observedAt=max(s["endedAt"] for s in spans),
                              effectiveFrom=f"{first_seen}T00:00:00Z", run=RUN))
    rare, sampled = [], 0
    for (svc, peer, day), group in sorted(edges.items()):
        p = min((v for k, v in probs.items() if k[0] == svc and k[1] == peer and k[2] == day), default=1.0)
        if p < 1.0:
            sampled += 1
            if len(group) < RARE:
                rare.append({"service": svc, "peer": peer, "day": day, "spans": len(group),
                             "samplingProbability": round(p, 4)})
        eff.rels.append(rel("CALLS", ("Application", {"tenant": TENANT, "id": svc}),
                            ("Application", {"tenant": TENANT, "id": peer}),
                            {"tenant": TENANT, "source": "otlp", "sourceId": f"{svc}->{peer}@{day}", "version": 1},
                            spanCount=len(group), p99Ms=_p99([g["durationMs"] for g in group]), evidence="trace",
                            observedAt=max(g["endedAt"] for g in group), effectiveFrom=f"{day}T00:00:00Z",
                            run=RUN))
    outcome = {"spans": len(spans), "edges": len(edges), "sampledEdges": sampled, "possiblyIncomplete": rare}
    return eff, outcome


def exchange(raw: bytes, case: str) -> Exchange:
    spans, meta = parse(raw)
    eff, outcome = aggregate(spans, meta["probabilities"])
    outcome["droppedAttributes"] = meta["droppedAttributes"]
    return Exchange(normalized=[{k: v for k, v in s.items() if k != "endedAt"} for s in spans], effect=eff,
                    outcome=outcome)


def live_check(env) -> LiveResult:
    # The collector opens its output file at start-up (the bind-mounted live/out), so the check reads only what is
    # appended after its own request: earlier runs' spans stay in the file and must not count.
    out = HERE / "live/out/traces.jsonl"
    port = env.port("collector", 4318)
    health = env.port("collector", 13133)
    env.wait_for(lambda: env.http("GET", f"http://127.0.0.1:{health}/")[0] == 200, 60)
    offset = out.stat().st_size if out.is_file() else 0
    status, body = env.http("POST", f"http://127.0.0.1:{port}/v1/traces",
                            (HERE / "fixtures/happy.otlp.json").read_bytes())
    if status != 200:
        raise RuntimeError(f"collector refused the spans: HTTP {status} {body[:300]!r}")
    want = len(parse((HERE / "fixtures/happy.otlp.json").read_bytes())[0])

    def written():
        if not out.is_file():
            return None
        new = out.read_bytes()[offset:]
        return new if new.strip() and len(parse(new)[0]) >= want else None

    raw = env.wait_for(written, 30)
    _, metrics = env.http("GET", f"http://127.0.0.1:{env.port('collector', 8888)}/metrics")
    version = next((line.split('service_version="')[1].split('"')[0] for line in metrics.decode().splitlines()
                    if 'service_version="' in line), "unknown")
    return LiveResult(version=version, exchange=exchange(raw, "happy"),
                      detail={"collectorOutputBytes": len(raw), "receiver": "otlp/http", "exporter": "file"})


CONTRACT = Contract(
    id="T30",
    source_format="OTLP/JSON ExportTraceServiceRequest (OpenTelemetry protocol 1.x, JSON encoding)",
    ontology="operations",
    cases=[Case("happy", "fixtures/happy.otlp.json",
                "Client spans from two services aggregate into dated CALLS edges with span counts and p99 latency; "
                "the recovery application's call into auth-svc is the undocumented consumer S28 needs."),
           Case("edge", "fixtures/edge.otlp.json",
                "README acceptance: raw query parameters and account IDs in db.statement and url.full never leave the "
                "adapter (only service, peer, trace ID and duration are kept); a sampled edge seen once is reported "
                "as possibly incomplete.")],
    exchange=exchange,
    live=Live(kind="service", version="0.167.0", check=live_check, compose="live/compose.yml",
              note="otel/opentelemetry-collector-contrib:0.167.0, OTLP/HTTP receiver, file exporter"),
    activation="Point the services' OTLP exporters (or an existing collector's otlphttp exporter) at a collector "
               "with a file or Kafka exporter; run the adapter on what it writes. No query text or attribute other "
               "than service.name, peer.service and server.address is read.",
    upstream="OTLP 1.x; opentelemetry-collector-contrib 0.167.0",
    license="Apache-2.0",
)
