"""T18 Apache Cassandra: account-device observations by partition and time bucket → compact USED edges (README T18).

Source: cqlsh query output (Cassandra 5.0) of two tables, read partition by partition:
  cf.obs_extract (job, account, bucket, as_of, expected_rows)   the extract job's partition plan
  cf.device_obs  ((account, bucket), device, seen_at, expires_at, shared)   observations with explicit expiry
(live/schema.cql). The fixtures are the product's own output: captured from cassandra:5.0.5 with cqlsh.

Normalized: one record per observation row: device, account, bucket, expiresAt, seenAt, shared.
Effect (core): Account and Device nodes and one compact USED edge per (account, device, bucket) partition entry:
seenAt = last sighting in the bucket, effectiveFrom = first sighting, effectiveTo = the latest expiry, so the graph
keeps the source's expiry instead of holding the edge forever. Rows already expired at the job's as_of are not sent.
Outcome: partitions planned, read and incomplete (fewer rows than the plan expects), expired rows, unplanned
partitions.

Edge (README acceptance: "Retain expiry semantics and monitor missing partitions"): one planned partition returns no
rows (an incomplete read must alert, not look like "no activity"), and one observation expired before the job's as_of
(it is reported and never becomes an edge). Expiry is an explicit column; Cassandra's own TTL (which deletes the row
and so could not be reported) is not used for it.

Live (service): cassandra:5.0.5 (heap 512M). The happy fixture's rows are written with INSERTs through cqlsh, read
back with the same two SELECTs, and the adapter runs on cqlsh's output.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t18"
TENANT = "N"
SOURCE = "cassandra"
QUERY = ("SELECT job, account, bucket, as_of, expected_rows FROM cf.obs_extract; "
         "SELECT account, bucket, device, seen_at, expires_at, shared FROM cf.device_obs;")


def _ts(v: str) -> str:
    """cqlsh timestamp '2026-06-01 08:00:00.000000+0000' → '2026-06-01T08:00:00Z'."""
    return datetime.strptime(v, "%Y-%m-%d %H:%M:%S.%f%z").isoformat().replace("+00:00", "Z")


def tables(text: str) -> list[list[dict]]:
    """cqlsh tabular output → one list of row dicts per result set (header, dashes, rows, '(N rows)')."""
    out, lines, i = [], text.splitlines(), 0
    while i < len(lines):
        if i + 1 < len(lines) and lines[i].strip() and lines[i + 1].strip() and set(lines[i + 1].strip()) <= {"-", "+"}:
            cols = [c.strip() for c in lines[i].split("|")]
            rows, i = [], i + 2
            while i < len(lines) and lines[i].strip():
                rows.append(dict(zip(cols, (v.strip() for v in lines[i].split("|")), strict=True)))
                i += 1
            while i < len(lines) and not lines[i].strip():
                i += 1
            if i < len(lines) and lines[i].strip().startswith("("):
                n = int(lines[i].strip()[1:].split()[0])
                if n != len(rows):
                    raise ValueError(f"cqlsh reports {n} rows, {len(rows)} parsed")
            out.append(rows)
        i += 1
    return out


def parse(raw: bytes) -> tuple[list[dict], list[dict]]:
    plan_rows, obs_rows = tables(raw.decode())
    plan = sorted(({"job": r["job"], "account": r["account"], "bucket": r["bucket"], "asOf": _ts(r["as_of"]),
                    "expectedRows": int(r["expected_rows"])} for r in plan_rows),
                  key=lambda r: (r["account"], r["bucket"]))
    obs = sorted(({"device": r["device"], "account": r["account"], "bucket": r["bucket"],
                   "expiresAt": _ts(r["expires_at"]), "seenAt": _ts(r["seen_at"]), "shared": r["shared"] == "True"}
                  for r in obs_rows), key=lambda r: (r["account"], r["bucket"], r["device"], r["seenAt"]))
    return plan, obs


def exchange(raw: bytes, case: str) -> Exchange:
    plan, obs = parse(raw)
    as_of = {p["asOf"] for p in plan}
    if len(as_of) != 1:
        raise ValueError(f"one extract job per read, got as_of values {sorted(as_of)}")
    as_of = as_of.pop()
    found: dict[tuple[str, str], int] = {}
    for o in obs:
        found[(o["account"], o["bucket"])] = found.get((o["account"], o["bucket"]), 0) + 1
    planned = {(p["account"], p["bucket"]): p["expectedRows"] for p in plan}
    incomplete = [{"account": a, "bucket": b, "expected": n, "found": found.get((a, b), 0)}
                  for (a, b), n in sorted(planned.items()) if found.get((a, b), 0) < n]
    live = [o for o in obs if o["expiresAt"] > as_of]
    expired = [{"account": o["account"], "device": o["device"], "bucket": o["bucket"], "expiresAt": o["expiresAt"]}
               for o in obs if o["expiresAt"] <= as_of]
    groups: dict[tuple[str, str, str], list[dict]] = {}
    for o in live:
        groups.setdefault((o["account"], o["device"], o["bucket"]), []).append(o)
    eff = Effect()
    for acc in sorted({o["account"] for o in live}):
        first = min(o["seenAt"] for o in live if o["account"] == acc)
        eff.nodes.append(node("Account", {"tenant": TENANT, "id": acc}, source=SOURCE, sourceId=acc, version=1,
                              observedAt=as_of, effectiveFrom=first, run=RUN))
    for dev in sorted({o["device"] for o in live}):
        mine = [o for o in live if o["device"] == dev]
        eff.nodes.append(node("Device", {"tenant": TENANT, "id": dev}, shared=any(o["shared"] for o in mine),
                              source=SOURCE, sourceId=dev, version=1, observedAt=as_of,
                              effectiveFrom=min(o["seenAt"] for o in mine), run=RUN))
    for (acc, dev, bucket), g in sorted(groups.items()):
        eff.rels.append(rel("USED", ("Account", {"tenant": TENANT, "id": acc}), ("Device", {"tenant": TENANT, "id": dev}),
                            {"tenant": TENANT, "source": SOURCE, "sourceId": f"{acc}>{dev}@{bucket}", "version": 1},
                            seenAt=max(o["seenAt"] for o in g), observedAt=as_of,
                            effectiveFrom=min(o["seenAt"] for o in g), effectiveTo=max(o["expiresAt"] for o in g),
                            run=RUN))
    outcome = {"job": plan[0]["job"] if plan else None, "asOf": as_of, "partitionsPlanned": len(planned),
               "partitionsRead": len(found), "incompletePartitions": incomplete,
               "unplannedPartitions": sorted([a, b] for (a, b) in found if (a, b) not in planned),
               "rows": len(obs), "expired": expired, "edges": len(groups), "alert": bool(incomplete)}
    return Exchange(normalized=obs, effect=eff, outcome=outcome)


def _cql(v) -> str:
    return "true" if v is True else "false" if v is False else f"'{v}'"


def _cts(v: str) -> str:
    """'2026-06-01T08:00:00Z' → a CQL timestamp literal."""
    return f"'{v.replace('T', ' ').replace('Z', '+0000')}'"


def live_check(env) -> LiveResult:
    plan, obs = parse((HERE / "fixtures/happy.cqlsh.txt").read_bytes())
    stmts = [(HERE / "live/schema.cql").read_text()]
    for p in plan:
        stmts.append("INSERT INTO cf.obs_extract (job, account, bucket, as_of, expected_rows) VALUES "
                     f"({_cql(p['job'])}, {_cql(p['account'])}, {_cql(p['bucket'])}, {_cts(p['asOf'])}, "
                     f"{p['expectedRows']});")
    for o in obs:
        stmts.append("INSERT INTO cf.device_obs (account, bucket, device, seen_at, expires_at, shared) VALUES "
                     f"({_cql(o['account'])}, {_cql(o['bucket'])}, {_cql(o['device'])}, {_cts(o['seenAt'])}, "
                     f"{_cts(o['expiresAt'])}, {_cql(o['shared'])});")
    env.exec("cassandra", "cqlsh", stdin="\n".join(stmts) + "\n", timeout=180)
    out = env.exec("cassandra", "cqlsh", "-e", QUERY)
    version = next(r["release_version"] for r in
                   tables(env.exec("cassandra", "cqlsh", "-e", "SELECT release_version FROM system.local"))[0])
    return LiveResult(version=version, exchange=exchange(out.encode(), "happy"),
                      detail={"inserted": len(plan) + len(obs), "cqlshOutputBytes": len(out)})


CONTRACT = Contract(
    id="T18",
    source_format="cqlsh 6.2 query output (Apache Cassandra 5.0) of cf.obs_extract and cf.device_obs (live/schema.cql)",
    ontology="core",
    cases=[Case("happy", "fixtures/happy.cqlsh.txt",
                "Five observations in three planned partitions become four compact USED edges (one per account, "
                "device and bucket) carrying last sighting and expiry; the shared kiosk device is flagged shared."),
           Case("edge", "fixtures/edge.cqlsh.txt",
                "README acceptance: retain expiry semantics and monitor missing partitions. The planned partition "
                "(T18-ACC-11, 2026-06-02) returns no rows and raises an alert; T18-DEV-12's observation expired on 5 "
                "June, before the job's as_of, and is reported, not sent; the surviving edges carry their expiry as "
                "effectiveTo. A read timeout or a lost replica is not simulated: the fixture shows only its symptom "
                "(fewer rows than planned).")],
    exchange=exchange,
    live=Live(kind="service", version="5.0.5", check=live_check, compose="live/compose.yml",
              note="cassandra:5.0.5, heap 512M, cqlsh inside the container"),
    activation="Have the observation writer maintain cf.obs_extract with each partition's row count; run the extract "
               "partition by partition (cqlsh, or a Spark job with the Cassandra connector writing the same rows) for "
               "the requested buckets and pass the result to the adapter.",
    upstream="Apache Cassandra 5.0.5 (CQL 3.4.7, cqlsh 6.2)",
    license="Apache-2.0",
)
