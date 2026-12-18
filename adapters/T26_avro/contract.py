"""T26 Apache Avro: payment events in Avro object container files → payment links (README T26).

Source: Avro object container files (OCF) of PaymentEvent records on topic payments.v1, as a Kafka Connect Avro
converter or a topic archiver writes them. The writer schema travels in the file; the reader schema is the core
contract's contracts/avro/payments.v1.avsc. The producer records its schema version in the file metadata
(cf.schemaVersion).

Normalized: one record per event the v1 reader can resolve: eventId, payer, payee, schemaVersion plus the envelope the
graph needs (tenant, source, sourceId, version, type, amountMinor, currency, effectiveFrom, observedAt).
Effect (core): Account nodes for payer and payee; one versioned Payment node per event (KEY tenant, source, sourceId,
version); SENT and TO for posted events; a reversal is a later version that SUPERSEDES the posted one and ends it
(effectiveTo on the posted payment and its SENT/TO).

Edge (README acceptance: "Contract-test optional fields and union types across versions"): a v2 writer adds an
optional field (channel), turns payee into a ["null","string"] union and adds an enum symbol. Every record is resolved
against the v1 reader with fastavro's own schema resolution; records that cannot resolve (null payee, unknown event
type) are rejected with their eventId and reason, never silently dropped, and the schema-level compatibility problems
are listed before any record is read. "Prevent silent loss of payment links."

Live (library): fastavro at the pinned version decodes the happy file, encodes it again into a new object container
file (deflate codec, new sync marker) and decodes that; the adapter's result must equal expected/happy.json.
"""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from pathlib import Path

import fastavro
from fastavro.read import SchemaResolutionError

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
READER = ROOT / "contracts/avro/payments.v1.avsc"
RUN = "x-t26"
PRIMITIVE_PROMOTIONS = {"int": {"long", "float", "double"}, "long": {"float", "double"}, "float": {"double"},
                        "string": {"bytes"}, "bytes": {"string"}}


def reader_schema() -> dict:
    return json.loads(READER.read_text())


def _iso(v) -> str:
    if isinstance(v, datetime):
        return v.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return datetime.fromtimestamp(v / 1000, UTC).isoformat().replace("+00:00", "Z")


def _kind(t):
    """The Avro type name of a schema node ('null', 'string', 'record', 'enum', 'union', ...)."""
    if isinstance(t, list):
        return "union"
    if isinstance(t, dict):
        return t["type"] if t["type"] in ("record", "enum", "array", "map", "fixed") else _kind(t["type"])
    return t


def _resolves(w, r) -> list[str]:
    """Why a writer type cannot be read as the reader type (Avro specification, schema resolution); [] if it can."""
    if isinstance(w, list):
        return [f"writer union branch {_kind(b)} has no match in reader {_kind(r)}" for b in w if _resolves(b, r)]
    if isinstance(r, list):
        return [] if any(not _resolves(w, b) for b in r) else [f"writer {_kind(w)} matches no reader union branch"]
    wk, rk = _kind(w), _kind(r)
    if wk == "enum" and rk == "enum":
        extra = sorted(set(w["symbols"]) - set(r["symbols"]))
        return [] if not extra or r.get("default") else [f"writer symbols {extra} unknown to the reader enum"]
    if wk == rk or rk in PRIMITIVE_PROMOTIONS.get(wk, ()):
        return []
    return [f"writer {wk} cannot be read as {rk}"]


def compatibility(writer: dict, reader: dict) -> dict:
    """Can data written with `writer` be read with `reader`? Field-level problems, dropped writer-only fields."""
    wf = {f["name"]: f for f in writer["fields"]}
    rf = {f["name"]: f for f in reader["fields"]}
    problems = []
    for name, f in rf.items():
        if name not in wf:
            if "default" not in f:
                problems.append(f"{name}: reader field missing from the writer and has no default")
            continue
        problems += [f"{name}: {p}" for p in _resolves(wf[name]["type"], f["type"])]
    return {"compatible": not problems, "problems": sorted(problems),
            "droppedWriterFields": sorted(set(wf) - set(rf))}


def decode(raw: bytes) -> tuple[list[dict], dict]:
    """An object container file → (normalized events the v1 reader resolves, meta with rejections and compatibility)."""
    rd = fastavro.reader(io.BytesIO(raw))
    writer = rd.writer_schema
    reader = reader_schema()
    version = int((rd.metadata or {}).get("cf.schemaVersion", "1"))
    parsed_w, parsed_r = fastavro.parse_schema(writer), fastavro.parse_schema(reader)
    out, rejected = [], []
    for rec in rd:
        buf = io.BytesIO()
        fastavro.schemaless_writer(buf, parsed_w, rec)
        buf.seek(0)
        try:
            ev = fastavro.schemaless_reader(buf, parsed_w, parsed_r)
        except SchemaResolutionError as e:  # the library's own resolution refuses the record: report it
            rejected.append({"eventId": rec.get("eventId"), "reason": str(e).splitlines()[0][:160]})
            continue
        out.append({"eventId": ev["eventId"], "payer": ev["payer"], "payee": ev["payee"], "schemaVersion": version,
                    "tenant": ev["tenant"], "source": ev["source"], "sourceId": ev["sourceId"],
                    "version": ev["version"], "type": ev["type"], "amountMinor": ev["amountMinor"],
                    "currency": ev["currency"], "effectiveFrom": _iso(ev["effectiveFrom"]),
                    "observedAt": _iso(ev["observedAt"])})
    out.sort(key=lambda r: (r["sourceId"], r["version"], r["eventId"]))
    rejected.sort(key=lambda r: r["eventId"])
    return out, {"schemaVersion": version, "codec": rd.codec, "rejected": rejected,
                 "compatibility": compatibility(writer, reader)}


def ended(events: list[dict]) -> dict[str, str]:
    """sourceId → when a reversal ended the posted payment."""
    return {e["sourceId"]: e["effectiveFrom"] for e in events if e["type"] == "payment_reversed"}


def effect(events: list[dict], run: str = RUN) -> Effect:
    eff = Effect()
    end = ended(events)
    accounts: dict[tuple, dict] = {}
    for e in events:
        for acc in (e["payer"], e["payee"]):
            env = {"source": e["source"], "sourceId": acc, "version": 1, "observedAt": e["observedAt"],
                   "effectiveFrom": e["effectiveFrom"], "run": run}
            prev = accounts.get((e["tenant"], acc))
            if prev is None or env["effectiveFrom"] < prev["effectiveFrom"]:
                accounts[(e["tenant"], acc)] = env
    for (tenant, acc), env in sorted(accounts.items()):
        eff.nodes.append(node("Account", {"tenant": tenant, "id": acc}, **env))
    for e in events:
        vkey = {"tenant": e["tenant"], "source": e["source"], "sourceId": e["sourceId"], "version": e["version"]}
        until = end.get(e["sourceId"]) if e["type"] == "payment_posted" else None
        env = {"observedAt": e["observedAt"], "effectiveFrom": e["effectiveFrom"], "effectiveTo": until, "run": run}
        eff.nodes.append(node("Payment", vkey, id=e["sourceId"], eventId=e["eventId"], type=e["type"],
                              amountMinor=e["amountMinor"], currency=e["currency"], **env))
        if e["type"] == "payment_posted":
            eff.rels.append(rel("SENT", ("Account", {"tenant": e["tenant"], "id": e["payer"]}), ("Payment", vkey),
                                dict(vkey), **env))
            eff.rels.append(rel("TO", ("Payment", vkey), ("Account", {"tenant": e["tenant"], "id": e["payee"]}),
                                dict(vkey), **env))
        else:
            prev = next((p for p in events if p["sourceId"] == e["sourceId"] and p["version"] < e["version"]), None)
            if prev:
                eff.rels.append(rel("SUPERSEDES", ("Payment", vkey), ("Payment", {**vkey, "version": prev["version"]}),
                                    dict(vkey), **env))
    return eff


def exchange(raw: bytes, case: str) -> Exchange:
    events, meta = decode(raw)
    outcome = {"accepted": len(events), "rejected": meta["rejected"], "schemaVersion": meta["schemaVersion"],
               "compatibility": meta["compatibility"],
               "reversed": sorted(ended(events)),
               "links": sorted({(e["payer"], e["payee"]) for e in events if e["type"] == "payment_posted"})}
    outcome["links"] = [list(x) for x in outcome["links"]]
    return Exchange(normalized=events, effect=effect(events), outcome=outcome)


def live_check(env) -> LiveResult:
    raw = (HERE / "fixtures/happy.avro").read_bytes()
    rd = fastavro.reader(io.BytesIO(raw))
    records = list(rd)
    meta = {k: v for k, v in (rd.metadata or {}).items() if not k.startswith("avro.")}
    buf = io.BytesIO()
    fastavro.writer(buf, fastavro.parse_schema(rd.writer_schema), records, codec="deflate", metadata=meta)
    again = buf.getvalue()
    if again == raw:
        raise RuntimeError("re-encoding produced identical bytes: the round trip did not exercise the encoder")
    return LiveResult(version=fastavro.__version__, exchange=exchange(again, "happy"),
                      detail={"inputCodec": rd.codec, "outputCodec": "deflate", "records": len(records),
                              "inputBytes": len(raw), "outputBytes": len(again)})


CONTRACT = Contract(
    id="T26",
    source_format="Avro object container files of PaymentEvent (Avro 1.12 specification), writer schema embedded; "
                  "reader schema contracts/avro/payments.v1.avsc",
    ontology="core",
    cases=[Case("happy", "fixtures/happy.avro",
                "Four v1 events (three postings and one reversal) decode into versioned Payment nodes with SENT and "
                "TO links; the reversal supersedes its posting and ends it, so the link is not lost but stops being "
                "in force."),
           Case("edge", "fixtures/edge.avro",
                "README acceptance: optional fields and union types across versions. A v2 writer (fixtures/"
                "payments.v2.avsc) adds an optional channel, a ['null','string'] payee and a new enum symbol. Read "
                "with the v1 reader: channel is dropped and reported, the records that resolve are kept, the null "
                "payee and the unknown event type are rejected by fastavro's resolution with their eventIds, and the "
                "schema check lists both problems. Registry-side compatibility enforcement (a Schema Registry "
                "refusing the v2 subject) is not exercised here.")],
    exchange=exchange,
    live=Live(kind="library", version="1.14.0", check=live_check,
              note="fastavro 1.14.0 in-process: decode the happy object container file, encode it again with the "
                   "deflate codec, decode that"),
    activation="Point the adapter at the object container files a Kafka Connect Avro converter or topic archiver "
               "writes for payments.v1 (or decode registry-framed messages with the registered writer schema), with "
               "contracts/avro/payments.v1.avsc as the reader schema. Run compatibility() on every new writer schema "
               "before deployment.",
    upstream="Apache Avro specification 1.12; fastavro 1.14.0",
    license="Apache-2.0 (Apache Avro); MIT (fastavro)",
)
