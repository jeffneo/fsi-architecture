"""T07 PostgreSQL adapter (architecture B): source tables -> ontology events -> Neo4j through the shared sink statements.

Commands (all scoped to one exact run ID, local endpoints only):
  seed-source  Write the generated rows for the postgres-b feed tables into PostgreSQL (the synthetic system of record).
  bootstrap    Read one consistent snapshot (REPEATABLE READ) plus the outbox high-water mark in the same transaction,
               check the rows hash-equal the generated fixture, apply them, then record the watermark.
  correct      Insert a correction fixture's rows and their outbox events in one source transaction.
  apply        Apply outbox events after the watermark, in outbox order. Duplicates are idempotent; events whose
               endpoints are missing are retried and hold the watermark back until they land. While the feed is
               paused nothing is applied; the consumer only records how many source events wait.
  pause        Pause the feed (fault injection): responses report stale until resume.
  resume       Clear the pause, then apply what waited.
  baseline     Recursive SQL ownership paths (the incumbent method) for comparison with the graph tool.
  reset        Delete one run's rows from PostgreSQL.

Usage: python -m adapters.T07_postgresql.sync <command> --run demo42 [...]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

import psycopg

from graph.connection import UnsafeTarget, _env_file, assert_run_id, driver
from graph.load import LoadError, read_run
from graph.ontology import Ontology
from graph.sink import apply_events, event_from_row, feeds
from graph.tools import run_tool

ROOT = Path(__file__).resolve().parents[2]
FEED = "postgres-b"
BASELINE_SQL = Path(__file__).with_name("baseline.sql")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "postgres"}
EVIDENCE = ROOT / "evidence/runs"


# ---------- connection ----------
def pg_settings() -> dict:
    f = _env_file()
    return {"host": os.environ.get("POSTGRES_HOST", "127.0.0.1"),
            "port": int(os.environ.get("POSTGRES_PORT") or f.get("POSTGRES_PORT") or 5432),
            "dbname": "connected_finance", "user": "cf",
            "password": os.environ.get("POSTGRES_PASSWORD") or f.get("POSTGRES_PASSWORD", "")}


def connect(write: bool = False) -> psycopg.Connection:
    s = pg_settings()
    if write and s["host"] not in LOCAL_HOSTS:
        raise UnsafeTarget(f"refusing to write to non-local PostgreSQL host {s['host']!r}")
    if not s["password"]:
        raise RuntimeError("no PostgreSQL password: run `make env`")
    return psycopg.connect(**s)


# ---------- row mapping (source columns <-> ontology table columns) ----------
def _ts(v: datetime | None) -> str:
    return "" if v is None else v.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _txt(v) -> str:
    """Normalize source text: CHAR padding and stray whitespace are not part of an identifier or a name."""
    return "" if v is None else str(v).strip()


def _env(r: dict, source_id: str) -> dict:
    return {"tenant": _txt(r["tenant"]), "source": _txt(r["source"]), "sourceId": source_id,
            "version": str(r["version"]), "observedAt": _ts(r["observed_at"]),
            "effectiveFrom": _ts(r["effective_from"]), "effectiveTo": _ts(r["effective_to"]), "run": r["run"]}


SOURCE_QUERIES = {
    "parties": "SELECT * FROM party WHERE run = %(run)s",
    "accounts": "SELECT * FROM account WHERE run = %(run)s",
    "holds": "SELECT * FROM account_holder WHERE run = %(run)s",
    "ownership": "SELECT * FROM ownership WHERE run = %(run)s",
}


def to_rows(table: str, r: dict) -> dict:
    if table == "parties":
        pid = _txt(r["party_id"])
        return _env(r, pid) | {"id": pid, "name": _txt(r["name"]), "partyType": _txt(r["party_type"])}
    if table == "accounts":
        aid = _txt(r["account_id"])
        return _env(r, aid) | {"id": aid}
    if table == "holds":
        pid, aid = _txt(r["party_id"]), _txt(r["account_id"])
        return _env(r, f"{pid}:{aid}") | {"partyId": pid, "accountId": aid}
    if table == "ownership":
        o, d = _txt(r["owner_id"]), _txt(r["owned_id"])
        link = f"{o}-{d}"
        return _env(r, link) | {
            "id": link, "stakeBps": str(r["stake_bps"]), "verifiedControl": "true" if r["verified_control"] else "false",
            "docId": _txt(r["doc_id"]), "supersedesDocId": _txt(r["supersedes_doc_id"]), "ownerId": o, "ownedId": d,
            "chunkId": _txt(r["doc_chunk_id"]), "prevVersion": str(r["version"] - 1) if r["version"] > 1 else ""}
    raise KeyError(table)


INSERTS = {
    "parties": ("INSERT INTO party (tenant, source, party_id, version, name, party_type, observed_at, effective_from, "
                "effective_to, run) VALUES (%(tenant)s, %(source)s, %(id)s, %(version)s, %(name)s, %(partyType)s, "
                "%(observedAt)s, %(effectiveFrom)s, %(effectiveTo)s, %(run)s)"),
    "accounts": ("INSERT INTO account (tenant, source, account_id, version, observed_at, effective_from, effective_to, "
                 "run) VALUES (%(tenant)s, %(source)s, %(id)s, %(version)s, %(observedAt)s, %(effectiveFrom)s, "
                 "%(effectiveTo)s, %(run)s)"),
    "holds": ("INSERT INTO account_holder (tenant, source, party_id, account_id, version, observed_at, effective_from, "
              "effective_to, run) VALUES (%(tenant)s, %(source)s, %(partyId)s, %(accountId)s, %(version)s, "
              "%(observedAt)s, %(effectiveFrom)s, %(effectiveTo)s, %(run)s)"),
    "ownership": ("INSERT INTO ownership (tenant, source, owner_id, owned_id, version, stake_bps, verified_control, "
                  "doc_id, doc_chunk_id, supersedes_doc_id, observed_at, effective_from, effective_to, run) VALUES "
                  "(%(tenant)s, %(source)s, %(ownerId)s, %(ownedId)s, %(version)s, %(stakeBps)s, %(verifiedControl)s, "
                  "%(docId)s, %(chunkId)s, %(supersedesDocId)s, %(observedAt)s, %(effectiveFrom)s, %(effectiveTo)s, "
                  "%(run)s)"),
}
DELETES = ["DELETE FROM party WHERE run = %(run)s", "DELETE FROM account WHERE run = %(run)s",
           "DELETE FROM account_holder WHERE run = %(run)s", "DELETE FROM ownership WHERE run = %(run)s",
           "DELETE FROM outbox WHERE run = %(run)s", "DELETE FROM party_review WHERE run = %(run)s"]


def _nulls(row: dict) -> dict:
    return {k: (None if v == "" else v) for k, v in row.items()}


def feed_tables() -> list[str]:
    return list(feeds()["feeds"][FEED]["tables"])


def _render(onto: Ontology, table: str, rows: list[dict]) -> bytes:
    """Same CSV rendering and ordering as seed.generate, so hashes are comparable."""
    import csv
    import io
    cols = [c["name"] for c in onto.tables[table]["columns"]]
    rows = sorted(rows, key=lambda r: tuple(r[c] for c in ("tenant", "source", "sourceId", "version")))
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(cols)
    for r in rows:
        w.writerow([r[c] for c in cols])
    return buf.getvalue().encode()


# ---------- commands ----------
def seed_source(run: str) -> dict:
    assert_run_id(run)
    _, tables = read_run(run)
    counts = {}
    with connect(write=True) as conn, conn.transaction():
        for q in DELETES:
            conn.execute(q, {"run": run})
        for t in feed_tables():
            for row in tables.get(t, []):
                conn.execute(INSERTS[t], _nulls(row))
            counts[t] = len(tables.get(t, []))
    return {"run": run, "inserted": counts}


def snapshot(run: str) -> tuple[dict[str, list[dict]], int, str]:
    """One REPEATABLE READ transaction: every feed table plus the outbox high-water mark and the source clock."""
    with connect() as conn:
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        conn.read_only = True
        with conn.transaction(), conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute("SELECT coalesce(max(outbox_id), 0) AS hw, now() AS at FROM outbox")
            mark = cur.fetchone()
            rows = {}
            for t in feed_tables():
                cur.execute(SOURCE_QUERIES[t], {"run": run})
                rows[t] = [to_rows(t, r) for r in cur.fetchall()]
    return rows, int(mark["hw"]), _ts(mark["at"])


def _order(table: str, rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: (r["tenant"], r["sourceId"], int(r["version"])))


def bootstrap(run: str, verify_against_fixture: bool = True) -> dict:
    assert_run_id(run)
    onto = Ontology.load().validate()
    rows, high_water, snap_at = snapshot(run)
    hashes = {t: hashlib.sha256(_render(onto, t, r)).hexdigest() for t, r in rows.items()}
    mismatches = []
    if verify_against_fixture:
        man, _ = read_run(run)
        for t, h in hashes.items():
            if man["sha256"].get(f"{t}.csv") != h:
                mismatches.append(t)
        if mismatches:
            raise LoadError(f"PostgreSQL rows differ from the generated fixture for {mismatches}; "
                            "run seed-source or regenerate")
    statements = _statements()
    events = [event_from_row(onto, t, r) for t in feed_tables() for r in _order(t, rows[t])]
    drv, db = driver(write=True)
    with drv, drv.session(database=db) as s:
        out = apply_events(s, events, statements)
        if out.rejected or out.pending:
            raise LoadError(f"bootstrap incomplete: {out.as_dict()}; first problem: "
                            f"{(out.rejected or out.pending)[0]}")
        run_tool(s, "source_watermark_set", feed=FEED, run=run, position=high_water, appliedAt=_now(),
                 snapshotAt=snap_at)
    review = review_duplicates(run, onto)
    return {"run": run, "feed": FEED, "snapshotAt": snap_at, "watermark": high_water, "sha256": hashes,
            "matchesFixture": verify_against_fixture and not mismatches, **out.as_dict(), "reviewCandidates": review}


def correct(run: str, fixture: str) -> dict:
    """Apply a correction fixture to the source: new versions plus outbox events, one transaction."""
    assert_run_id(run)
    onto = Ontology.load().validate()
    fx = json.loads((ROOT / "seed/fixtures" / fixture / "ownership.json").read_text())
    written = []
    with connect(write=True) as conn, conn.transaction():
        for r in fx["records"]:
            link = f"{r['ownerId']}-{r['ownedId']}"
            row = {"tenant": fx["tenant"], "source": "registry", "sourceId": link, "version": str(r["version"]),
                   "observedAt": r["observedAt"], "effectiveFrom": r["effectiveFrom"],
                   "effectiveTo": r.get("effectiveTo") or "", "run": run, "id": link, "stakeBps": str(r["stakeBps"]),
                   "verifiedControl": "true" if r["verifiedControl"] else "false", "docId": r.get("docId") or "",
                   "supersedesDocId": r.get("supersedesDocId") or "", "ownerId": r["ownerId"],
                   "ownedId": r["ownedId"], "chunkId": (r.get("chunkId") or "") if r.get("docId") else "",
                   "prevVersion": str(r["version"] - 1)}
            exists = conn.execute("SELECT 1 FROM ownership WHERE tenant=%s AND owner_id=%s AND owned_id=%s AND "
                                  "version=%s", (fx["tenant"], r["ownerId"], r["ownedId"], r["version"])).fetchone()
            if exists:
                continue
            conn.execute(INSERTS["ownership"], _nulls(row))
            ev = event_from_row(onto, "ownership", row)
            conn.execute("INSERT INTO outbox (tenant, aggregate_type, aggregate_id, version, event_type, payload, run) "
                         "VALUES (%s, 'ownership', %s, %s, 'ownership.versioned', %s, %s)",
                         (fx["tenant"], link, r["version"], json.dumps(ev), run))
            written.append(f"{link} v{r['version']}")
    return {"run": run, "fixture": fixture, "written": written}


def _watermark(s, run: str) -> dict:
    w = next((w for w in run_tool(s, "source_watermarks", run=run) if w["feed"] == FEED), None)
    if w is None:
        raise LoadError(f"no {FEED} watermark for run {run}: run bootstrap first")
    return w


def _waiting(run: str, pos: int) -> list[dict]:
    with connect() as conn, conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
        cur.execute("SELECT outbox_id, payload FROM outbox WHERE run = %s AND outbox_id > %s ORDER BY outbox_id",
                    (run, pos))
        return cur.fetchall()


def pause(run: str) -> dict:
    """Pause the feed: apply stops, and the watermark records when and how many source events wait."""
    assert_run_id(run)
    drv, db = driver(write=True)
    with drv, drv.session(database=db) as s:
        w = _watermark(s, run)
        paused_at = w["pausedAt"] or _now()
        rows = run_tool(s, "source_watermark_pause", feed=FEED, run=run, pausedAt=paused_at,
                        pendingEvents=len(_waiting(run, w["position"])))
    return {"run": run, "feed": FEED, **rows[0]}


def resume(run: str) -> dict:
    """Clear the pause, then apply the events that waited."""
    assert_run_id(run)
    drv, db = driver(write=True)
    with drv, drv.session(database=db) as s:
        _watermark(s, run)
        run_tool(s, "source_watermark_pause", feed=FEED, run=run, pausedAt="", pendingEvents=0)
    return {"resumed": True, **apply(run)}


def apply(run: str) -> dict:
    assert_run_id(run)
    statements = _statements()
    drv, db = driver(write=True)
    with drv, drv.session(database=db) as s:
        w = _watermark(s, run)
        pos = w["position"]
        batch = _waiting(run, pos)
        if w["pausedAt"]:
            run_tool(s, "source_watermark_pause", feed=FEED, run=run, pausedAt=w["pausedAt"],
                     pendingEvents=len(batch))
            return {"run": run, "feed": FEED, "from": pos, "watermark": pos, "read": 0, "accepted": 0,
                    "paused": True, "pausedAt": w["pausedAt"], "pendingEvents": len(batch)}
        events = [b["payload"] for b in batch]
        out = apply_events(s, events, statements)
        blocked = {json.dumps(p["event"], sort_keys=True) for p in out.pending + out.rejected}
        new_pos = pos
        for b in batch:  # the watermark stops before the first event that has not landed
            if json.dumps(b["payload"], sort_keys=True) in blocked:
                break
            new_pos = b["outbox_id"]
        if new_pos > pos:
            run_tool(s, "source_watermark_set", feed=FEED, run=run, position=new_pos, appliedAt=_now(),
                     snapshotAt=_now())
    review = review_duplicates(run, Ontology.load().validate())
    return {"run": run, "feed": FEED, "from": pos, "watermark": new_pos, "read": len(batch), **out.as_dict(),
            "rejectedEvents": out.rejected, "reviewCandidates": review}


_LEGAL_FORMS = {"inc", "incorporated", "ltd", "limited", "llc", "plc", "corp", "corporation", "gmbh", "ag", "sa"}


def name_key(name: str) -> str:
    """Matching key for review only: case, accents, punctuation, spacing and legal-form suffixes ignored."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().casefold()
    words = re.sub(r"[^a-z0-9 ]+", " ", s).split()
    while words and words[-1] in _LEGAL_FORMS:
        words.pop()
    return " ".join(words)


def review_duplicates(run: str, onto: Ontology) -> list[dict]:
    """Parties with the same name key but different legal IDs go to human review. Nothing is merged."""
    del onto
    with connect(write=True) as conn, conn.transaction():
        rows = conn.execute("SELECT DISTINCT tenant, party_id, name FROM party WHERE run = %s", (run,)).fetchall()
        groups: dict[tuple[str, str], set[str]] = {}
        for tenant, pid, name in rows:
            groups.setdefault((tenant.strip(), name_key(name)), set()).add(pid.strip())
        out = []
        for (tenant, key), ids in sorted(groups.items()):
            if len(ids) < 2:
                continue
            conn.execute("INSERT INTO party_review (tenant, name_key, party_ids, reason, run) VALUES "
                         "(%s, %s, %s, 'duplicate-name', %s) ON CONFLICT (tenant, name_key, run) "
                         "DO UPDATE SET party_ids = EXCLUDED.party_ids", (tenant, key, sorted(ids), run))
            out.append({"tenant": tenant, "nameKey": key, "partyIds": sorted(ids), "status": "open"})
    return out


def baseline(tenant: str, party_id: str, as_of: str) -> list[dict]:
    """Recursive SQL baseline: same as-of rule, hop limit, cycle and truncation flags as the graph tool."""
    sql = BASELINE_SQL.read_text()
    with connect() as conn, conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
        cur.execute(sql, {"tenant": tenant, "party": party_id, "as_of": as_of, "max_hops": 6})
        rows = cur.fetchall()
    out = []
    for r in rows:
        hops = r["hops"]
        verified = 0
        for h in hops:
            if not h["verifiedControl"]:
                break
            verified += 1
        out.append({"chain": r["chain"], "hops": hops, "cumulativeStakeBps": r["cumulative_bps"],
                    "verifiedPrefix": r["chain"][: verified + 1] if verified else [], "circular": r["circular"],
                    "truncated": r["truncated"]})
    return out


def hierarchy_parents(tenant: str, as_of: str) -> dict[str, str]:
    """Architecture C baseline: issuer -> one-level majority parent from the system of record (hierarchy_join.sql)."""
    sql = (Path(__file__).parent / "hierarchy_join.sql").read_text()
    with connect() as conn, conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
        cur.execute(sql, {"tenant": tenant, "as_of": as_of})
        return {r["issuer_id"]: r["parent_id"] for r in cur.fetchall()}


def reset(run: str) -> dict:
    assert_run_id(run)
    deleted = {}
    with connect(write=True) as conn, conn.transaction():
        for q in DELETES:
            deleted[q.split()[2]] = conn.execute(q, {"run": run}).rowcount
    return {"run": run, "deleted": deleted}


def _statements() -> dict[str, str]:
    gen = json.loads((ROOT / "graph/generated/sink.json").read_text())
    return {t: v["statement"] for t, v in gen["tables"].items()}


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["seed-source", "bootstrap", "correct", "apply", "pause", "resume", "baseline", "reset"])
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--fixture", default="b-correction")
    ap.add_argument("--tenant", default="N")
    ap.add_argument("--party", default="CO")
    ap.add_argument("--as-of", default="2026-06-01T12:00:00Z")
    a = ap.parse_args(argv)
    try:
        if a.command == "seed-source":
            rep = seed_source(a.run)
        elif a.command == "bootstrap":
            rep = bootstrap(a.run)
        elif a.command == "correct":
            rep = correct(a.run, a.fixture)
        elif a.command == "apply":
            rep = apply(a.run)
        elif a.command == "pause":
            rep = pause(a.run)
        elif a.command == "resume":
            rep = resume(a.run)
        elif a.command == "baseline":
            rep = baseline(a.tenant, a.party, a.as_of)
        else:
            rep = reset(a.run)
    except (LoadError, UnsafeTarget, ValueError, psycopg.OperationalError) as e:
        print(f"T07 {a.command}: FAILED: {e}", file=sys.stderr)
        return 1
    if a.command in ("bootstrap", "apply"):
        out = EVIDENCE / a.run
        out.mkdir(parents=True, exist_ok=True)
        (out / f"t07-{a.command}.json").write_text(json.dumps(rep, indent=2, default=str) + "\n")
    print(json.dumps(rep, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
