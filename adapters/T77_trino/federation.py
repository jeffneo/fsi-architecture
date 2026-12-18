"""Architecture F federation (T77): holdings in the lake and pricing and CRM records in PostgreSQL, joined through Trino.

Flagship (`federate`):
1. publishes the run's sources: pricing and CRM tables in PostgreSQL schema f_sources (read by Trino through a
   read-only role) and the holdings positions as an Iceberg table lake.holdings.positions (Parquet), recording the
   Iceberg snapshot ID of the write;
2. runs federated queries pinned to that snapshot (FOR VERSION AS OF), selecting only what the incident question
   needs: positions in securities the pricing system prices, those prices, and the client accounts the holding
   portfolios back;
3. writes the selected rows through the shared statements (feeds holdings and federation), stamped with the catalog
   and table each came through (sourceCatalog);
4. reconciles row counts and totals between each source, the federated result and the graph, and fails on any
   difference. Evidence: evidence/runs/<run>/f-federation.json.

Local (`apply_local`): the federation feed's rows from the run's files, through the same statements. Both paths build
the same graph apart from sourceCatalog (tests/golden/test_scene_f.py).

Usage: python -m adapters.T77_trino.federation federate --run demo42
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from adapters.T07_postgresql import sync as pg
from graph.connection import _env_file, assert_run_id, driver
from graph.load import LoadError, read_run
from graph.ontology import Ontology
from graph.sink import apply_events, column_types, event_from_row
from graph.tools import run_tool

ROOT = Path(__file__).resolve().parents[2]
FEED = "federation"
PG_TABLES = ("client_accounts", "prices", "backs")
LAKE = "lake.holdings.positions"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "trino"}


class FederationError(RuntimeError):
    pass


# ---------- Trino client (REST protocol: POST /v1/statement, follow nextUri) ----------
def trino_url() -> str:
    port = os.environ.get("TRINO_PORT") or _env_file().get("TRINO_PORT") or "8096"
    url = os.environ.get("CF_TRINO_URL", f"http://127.0.0.1:{port}").rstrip("/")
    if (urlparse(url).hostname or "") not in LOCAL_HOSTS:
        raise FederationError(f"refusing non-local Trino endpoint {url!r}")
    return url


def query(sql: str, timeout: float = 120.0) -> tuple[list[str], list[list]]:
    """Run one statement; returns (column names, rows). Raises with Trino's error message on failure."""
    headers = {"X-Trino-User": "cf-federation", "X-Trino-Source": "connected-finance-t77"}
    req = urllib.request.Request(trino_url() + "/v1/statement", data=sql.encode(), method="POST", headers=headers)
    deadline = time.monotonic() + timeout
    cols: list[str] = []
    rows: list[list] = []
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.loads(r.read())
        while True:
            if "error" in res:
                raise FederationError(f"Trino: {res['error'].get('message')}")
            if res.get("columns") and not cols:
                cols = [c["name"] for c in res["columns"]]
            rows += res.get("data", [])
            nxt = res.get("nextUri")
            if not nxt:
                return cols, rows
            if time.monotonic() > deadline:
                raise FederationError(f"Trino query exceeded {timeout}s")
            with urllib.request.urlopen(urllib.request.Request(nxt, headers=headers), timeout=30) as r:
                res = json.loads(r.read())
    except (OSError, http.client.HTTPException) as e:  # refused, reset, timed out, or not an HTTP server
        raise FederationError(f"Trino unreachable at {trino_url()} ({e}); run make up PROFILE=flagship") from e


def records(sql: str) -> list[dict]:
    cols, rows = query(sql)
    return [dict(zip(cols, r, strict=True)) for r in rows]


def lit(v) -> str:
    if v is None or v == "":
        return "NULL"
    if isinstance(v, int):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


# ---------- schemas derived from the ontology tables ----------
def _columns(onto: Ontology, table: str) -> list[tuple[str, str]]:
    """(column, INTEGER|STRING) in table order."""
    ctypes = column_types(onto, table)
    return [(c["name"], "INTEGER" if ctypes.get(c["name"], ("STRING",))[0] == "INTEGER" else "STRING")
            for c in onto.tables[table]["columns"]]


def _typed(v: str | None, typ: str):
    if v in (None, ""):
        return None
    return int(v) if typ == "INTEGER" else v


# ---------- 1. publish sources ----------
def publish_pg(run: str, onto: Ontology) -> dict:
    _, rows = read_run(run)
    counts = {}
    with pg.connect(write=True) as conn, conn.cursor() as cur:
        for t in PG_TABLES:
            cols = _columns(onto, t)
            # unquoted, so PostgreSQL folds names to lower case, as Trino reads them
            ddl = ", ".join(f'{c} {"bigint" if typ == "INTEGER" else "text"}' for c, typ in cols)
            cur.execute(f"CREATE TABLE IF NOT EXISTS f_sources.{t} ({ddl})")
            cur.execute(f"DELETE FROM f_sources.{t} WHERE run = %s", (run,))
            names = ", ".join(c for c, _ in cols)
            marks = ", ".join(["%s"] * len(cols))
            data = [tuple(_typed(r.get(c), typ) for c, typ in cols) for r in rows.get(t, [])]
            cur.executemany(f"INSERT INTO f_sources.{t} ({names}) VALUES ({marks})", data)
            counts[t] = len(data)
        conn.commit()
    return counts


def publish_lake(run: str, onto: Ontology) -> dict:
    _, rows = read_run(run)
    cols = _columns(onto, "positions")
    query("CREATE SCHEMA IF NOT EXISTS lake.holdings")
    ddl = ", ".join(f'{c} {"bigint" if typ == "INTEGER" else "varchar"}' for c, typ in cols)
    query(f"CREATE TABLE IF NOT EXISTS {LAKE} ({ddl}) WITH (format = 'PARQUET')")
    query(f"DELETE FROM {LAKE} WHERE run = {lit(run)}")
    data = rows.get("positions", [])
    if data:
        values = ", ".join("(" + ", ".join(lit(_typed(r.get(c), typ)) for c, typ in cols) + ")" for r in data)
        query(f"INSERT INTO {LAKE} VALUES {values}")
    sid = query('SELECT snapshot_id FROM lake.holdings."positions$snapshots" ORDER BY committed_at DESC LIMIT 1')[1]
    return {"rows": len(data), "snapshotId": int(sid[0][0])}


# ---------- 2. federated selection ----------
def selection_sql(run: str, sid: int) -> dict[str, str]:
    """The selected rows, each query reading the lake pinned to snapshot sid."""
    r = lit(run)
    lake = f"{LAKE} FOR VERSION AS OF {sid}"
    priced = f"SELECT securityId FROM pg.f_sources.prices WHERE run = {r}"
    held = f"SELECT portfolioId FROM {lake} WHERE run = {r} AND securityId IN ({priced})"
    backs = f"SELECT clientAccountId FROM pg.f_sources.backs WHERE run = {r} AND portfolioId IN ({held})"
    return {
        "positions": f"SELECT * FROM {lake} WHERE run = {r} AND securityId IN ({priced}) ORDER BY id",
        "prices": f"SELECT * FROM pg.f_sources.prices WHERE run = {r} AND securityId IN "
                  f"(SELECT securityId FROM {lake} WHERE run = {r}) ORDER BY id, version",
        "backs": f"SELECT * FROM pg.f_sources.backs WHERE run = {r} AND portfolioId IN ({held}) ORDER BY sourceId",
        "client_accounts": f"SELECT * FROM pg.f_sources.client_accounts WHERE run = {r} AND id IN ({backs}) "
                           f"ORDER BY id",
        # The T77 data contract: securityId, portfolioId, units, priceMinor, sourceCatalog, one row per position and
        # price version. Used for evidence and reconciliation; the graph gets the rows above.
        "joined": f"SELECT p.securityId, p.portfolioId, p.units, pr.version AS priceVersion, pr.priceMinor, "
                  f"pr.priceScale, '{LAKE}@{sid} + pg.f_sources.prices' AS sourceCatalog "
                  f"FROM {lake} p JOIN pg.f_sources.prices pr ON pr.tenant = p.tenant AND pr.run = p.run "
                  f"AND pr.securityId = p.securityId WHERE p.run = {r} ORDER BY p.securityId, p.portfolioId, "
                  f"pr.version",
    }


def _catalog(table: str, sid: int) -> str:
    return f"{LAKE}@{sid}" if table == "positions" else f"pg.f_sources.{table}"


def _statements(*feed_ids: str) -> dict[str, str]:
    gen = json.loads((ROOT / "graph/generated/sink.json").read_text())
    return {t: spec["statement"] for t, spec in gen["tables"].items() if spec["feed"] in feed_ids}


def _events(onto: Ontology, table: str, rows: list[dict], catalog: str | None) -> list[dict]:
    out = []
    for r in rows:
        row = {k: ("" if v is None else str(v)) for k, v in r.items()}
        # Trino lower-cases identifiers; restore the ontology's column names
        names = {c["name"].lower(): c["name"] for c in onto.tables[table]["columns"]}
        row = {names.get(k.lower(), k): v for k, v in row.items()}
        if "sourceCatalog" in names.values():
            row["sourceCatalog"] = catalog or ""
        out.append(event_from_row(onto, table, row))
    return out


def _apply(events: list[dict], stmts: dict[str, str]) -> dict:
    drv, db = driver(write=True)
    with drv, drv.session(database=db) as s:
        out = apply_events(s, events, stmts)
    if out.rejected or out.pending:
        raise LoadError(f"federation left rejected/pending rows: {out.rejected or out.pending}")
    return {"accepted": out.accepted, "duplicate": out.duplicate}


# ---------- local profile ----------
def apply_local(run: str) -> dict:
    assert_run_id(run)
    onto = Ontology.load().validate()
    _, rows = read_run(run)
    events = [e for t in PG_TABLES for e in sorted(_events(onto, t, rows.get(t, []), None),
                                                    key=lambda e: (e["tenant"], e["sourceId"], e["version"]))]
    return {"feed": FEED, "events": len(events), **_apply(events, _statements(FEED))}


# ---------- flagship ----------
def federate(run: str, write_evidence: bool = True) -> dict:
    assert_run_id(run)
    onto = Ontology.load().validate()
    t0 = time.perf_counter()
    sources = {"postgresql": publish_pg(run, onto), "lake": publish_lake(run, onto)}
    sid = sources["lake"]["snapshotId"]
    sql = selection_sql(run, sid)
    t1 = time.perf_counter()
    selected = {k: records(q) for k, q in sql.items()}
    t2 = time.perf_counter()
    order = ["positions", "client_accounts", "prices", "backs"]
    events = []
    for t in order:
        evs = _events(onto, t, selected[t], _catalog(t, sid))
        events += sorted(evs, key=lambda e: (e["tenant"], e["sourceId"], e["version"]))
    applied = _apply(events, _statements(FEED, "holdings"))
    rec = reconcile(run, sid, selected)
    out = {"run": run, "icebergSnapshotId": sid, "sources": sources,
           "selected": {k: len(v) for k, v in selected.items()}, "joined": selected["joined"],
           "applied": applied, "reconciliation": rec,
           "timingsMs": {"publish": round((t1 - t0) * 1000, 1), "federatedQueries": round((t2 - t1) * 1000, 1)},
           "queries": sql}
    if write_evidence:
        p = ROOT / "evidence/runs" / run / "f-federation.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, indent=2, default=str) + "\n")
    if not rec["ok"]:
        raise FederationError(f"reconciliation failed: {rec['differences']}")
    return out


def reconcile(run: str, sid: int, selected: dict[str, list[dict]]) -> dict:
    """Counts and totals of the selected rows: each source directly, the federated result, and the graph."""
    r = lit(run)
    secs = sorted({p["securityid"] for p in selected["positions"]})
    pfs = sorted({p["portfolioid"] for p in selected["positions"]})
    diffs = []
    # lake: read the pinned snapshot directly (no join)
    lake = records(f"SELECT count(*) AS n, coalesce(sum(units), 0) AS units FROM {LAKE} FOR VERSION AS OF {sid} "
                   f"WHERE run = {r} AND securityId IN ({', '.join(map(lit, secs)) or 'NULL'})")[0]
    fed_units = sum(p["units"] or 0 for p in selected["positions"])
    if (lake["n"], lake["units"]) != (len(selected["positions"]), fed_units):
        diffs.append({"source": "lake", "lake": lake, "federated": [len(selected["positions"]), fed_units]})
    # PostgreSQL: read the source tables directly
    with pg.connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*), coalesce(sum(priceminor), 0) FROM f_sources.prices WHERE run = %s "
                    "AND securityid = ANY(%s)", (run, secs))
        n_pr, sum_pr = (int(x) for x in cur.fetchone())
        cur.execute("SELECT count(*), coalesce(sum(sharebps), 0) FROM f_sources.backs WHERE run = %s "
                    "AND portfolioid = ANY(%s)", (run, pfs))
        n_b, sum_b = (int(x) for x in cur.fetchone())
    fed_pr = (len(selected["prices"]), sum(p["priceminor"] for p in selected["prices"]))
    fed_b = (len(selected["backs"]), sum(b["sharebps"] for b in selected["backs"]))
    if (n_pr, sum_pr) != fed_pr:
        diffs.append({"source": "pg.prices", "source_rows": [n_pr, sum_pr], "federated": fed_pr})
    if (n_b, sum_b) != fed_b:
        diffs.append({"source": "pg.backs", "source_rows": [n_b, sum_b], "federated": fed_b})
    # graph: read back through the canonical tools
    drv, db = driver()
    graph = {"positions": 0, "units": 0, "prices": 0, "priceMinor": 0, "backs": 0, "shareBps": 0}
    with drv, drv.session(database=db) as s:
        tenants = sorted({p["tenant"] for p in selected["positions"]})
        for t in tenants:
            for sec in secs:
                for p in run_tool(s, "security_positions", tenant=t, securityId=sec, asOf="9999-12-31T23:59:59Z"):
                    if p["sourceCatalog"] != f"{LAKE}@{sid}":
                        diffs.append({"graph": "position not stamped", "positionId": p["positionId"]})
                    graph["positions"] += 1
                    graph["units"] += p["units"]
                    graph["backs"] += len(p["clients"])
                    graph["shareBps"] += sum(c["shareBps"] for c in p["clients"])
            for pid in sorted({p["id"] for p in selected["prices"] if p["tenant"] == t}):
                for v in run_tool(s, "price_versions", tenant=t, priceId=pid, asOf="9999-12-31T23:59:59Z"):
                    graph["prices"] += 1
                    graph["priceMinor"] += v["priceMinor"]
    fed_graph = {"positions": len(selected["positions"]), "units": fed_units, "prices": fed_pr[0],
                 "priceMinor": fed_pr[1], "backs": fed_b[0], "shareBps": fed_b[1]}
    if graph != fed_graph:
        diffs.append({"source": "graph", "graph": graph, "federated": fed_graph})
    return {"ok": not diffs, "lake": lake, "postgresql": {"prices": [n_pr, sum_pr], "backs": [n_b, sum_b]},
            "federated": fed_graph, "graph": graph, "differences": diffs}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["federate", "apply-local"])
    ap.add_argument("--run", default="demo42")
    a = ap.parse_args(argv)
    out = federate(a.run) if a.command == "federate" else apply_local(a.run)
    print(json.dumps({k: v for k, v in out.items() if k not in ("queries", "joined")}, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
