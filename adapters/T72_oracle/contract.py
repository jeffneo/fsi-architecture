"""T72 Oracle Database: read-consistent facility snapshots (JDBC) → borrowers and facilities across loan books (README T72).

Source: JDBC snapshots of Oracle facility tables, one per JSON line, as the live check's ojdbc11 reader prints them:
  {"table", "scn", "query", "columns": [{"name", "typeName", "precision", "scale"}], "rows": [[string, ...]]}
Column metadata is ResultSetMetaData's (NUMBER(18,2) is precision 18, scale 2; an unconstrained NUMBER is precision 0,
scale -127); NUMBER values are BigDecimal.toPlainString(), DATE values ISO dates. A read-consistent snapshot is a query
AS OF SCN; scn is null for a plain read.

Normalized: one record per accepted row: table, facilityId, borrowerId, borrowerName, book, amountMinor, currency,
asOfDate. The SCN stays in the outcome (it is the source's clock, not a property of the facility).
"Map NUMBER scale explicitly": amounts become integer minor units through Decimal, never float. NUMBER(p,s) with s up
to the currency's minor digits is exact; an unconstrained NUMBER (scale -127) is accepted only when the value has no
more decimals than the currency allows, otherwise the row is rejected (never rounded).

Effect (core): Party per borrower (Company), Account per facility (a loan's ledger account; the core has no facility
label) and HOLDS from borrower to facility, from the latest read-consistent snapshot of each table.
Outcome: per snapshot the SCN and totals; borrower totals and the books each borrower spans ("which borrower groups
span separate loan books?"); rejected rows and snapshots with reasons.

README acceptance ("Test equivalent totals across source SCNs"): snapshots of the same table at different SCNs are
compared: the total and every borrower's total must be equal, with book moves listed (a facility moved between books
changes no exposure); a snapshot without an SCN is not read-consistent and is rejected, not merged.

Live: Oracle Database 23ai Free (gvenzl/oracle-free 23.26.4 slim, arm64 native). The check creates the happy
fixture's table and rows over Oracle JDBC (ojdbc11 23.26.4.0.0 from Maven Central), commits, reads the table back AS OF
the current SCN through ResultSetMetaData, and runs the adapter on that snapshot. The SCN differs per run, so the
normalized records and the effect are compared (they carry no SCN).
"""

from __future__ import annotations

import itertools
import json
import re
import subprocess
from decimal import Decimal, InvalidOperation
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t72"
TENANT = "N"
MINOR_DIGITS = {"USD": 2, "EUR": 2, "GBP": 2, "JPY": 0}
COLS = ("FACILITY_ID", "BORROWER_ID", "BORROWER_NAME", "BOOK", "AMOUNT", "CURRENCY", "AS_OF_DATE")
OJDBC = "com.oracle.database.jdbc:ojdbc11:23.26.4.0.0"


def _minor(value: str, col: dict, currency: str) -> tuple[int | None, str | None]:
    digits = MINOR_DIGITS.get(currency)
    if digits is None:
        return None, f"currency {currency!r} has no known minor unit"
    if col["typeName"] != "NUMBER":
        return None, f"AMOUNT is {col['typeName']}, not NUMBER"
    try:
        d = Decimal(value)
    except InvalidOperation:
        return None, f"AMOUNT {value!r} is not a number"
    scale = col["scale"]
    if scale != -127 and scale > digits:
        return None, f"AMOUNT is NUMBER({col['precision']},{scale}): more decimals than {currency}'s {digits}"
    minor = d.scaleb(digits)
    if minor != minor.to_integral_value():
        return None, (f"AMOUNT {value} in an unconstrained NUMBER has more decimals than {currency}'s {digits}; "
                      "not rounded")
    return int(minor), None


def parse(raw: bytes) -> list[dict]:
    return [json.loads(line) for line in raw.decode().splitlines() if line.strip()]


def exchange(raw: bytes, case: str) -> Exchange:
    snaps = parse(raw)
    normalized, rejected, summaries = [], [], []
    by_table: dict[str, list[tuple[int, list[dict]]]] = {}
    for i, s in enumerate(snaps):
        cols = {c["name"]: c for c in s["columns"]}
        missing = [c for c in COLS if c not in cols]
        if s.get("scn") is None or missing:
            rejected.append({"snapshot": i, "table": s["table"], "row": None,
                             "reason": "not read-consistent: no SCN (query without AS OF SCN)" if s.get("scn") is None
                             else f"missing columns {missing}"})
            continue
        idx = [c["name"] for c in s["columns"]]
        accepted = []
        for r in s["rows"]:
            row = dict(zip(idx, r, strict=True))
            amt, why = _minor(row["AMOUNT"], cols["AMOUNT"], row["CURRENCY"])
            if why:
                rejected.append({"snapshot": i, "table": s["table"], "row": row["FACILITY_ID"], "reason": why})
                continue
            accepted.append({"table": s["table"], "facilityId": row["FACILITY_ID"], "borrowerId": row["BORROWER_ID"],
                             "borrowerName": row["BORROWER_NAME"], "book": row["BOOK"], "amountMinor": amt,
                             "currency": row["CURRENCY"], "asOfDate": row["AS_OF_DATE"]})
        normalized += accepted
        by_table.setdefault(s["table"], []).append((s["scn"], accepted))
        summaries.append({"snapshot": i, "table": s["table"], "scn": s["scn"], "rows": len(accepted),
                          "totalMinor": sum(a["amountMinor"] for a in accepted)})
    normalized.sort(key=lambda r: (r["table"], r["facilityId"], r["asOfDate"], r["book"]))

    def totals(rows):
        out: dict[str, int] = {}
        for a in rows:
            out[a["borrowerId"]] = out.get(a["borrowerId"], 0) + a["amountMinor"]
        return out

    equivalence = []
    latest: list[dict] = []
    for table, reads in sorted(by_table.items()):
        reads.sort(key=lambda x: x[0])
        latest += reads[-1][1]
        for (s1, a1), (s2, a2) in itertools.pairwise(reads):
            b1 = {a["facilityId"]: a["book"] for a in a1}
            moves = sorted(({"facilityId": a["facilityId"], "from": b1[a["facilityId"]], "to": a["book"]}
                            for a in a2 if a["facilityId"] in b1 and b1[a["facilityId"]] != a["book"]),
                           key=lambda m: m["facilityId"])
            t1, t2 = totals(a1), totals(a2)
            equivalence.append({"table": table, "scns": [s1, s2],
                                "totalMinor": [sum(t1.values()), sum(t2.values())],
                                "equivalent": t1 == t2, "bookMoves": moves,
                                "differences": sorted(b for b in set(t1) | set(t2) if t1.get(b) != t2.get(b))})
    borrowers: dict[str, dict] = {}
    for a in latest:
        b = borrowers.setdefault(a["borrowerId"], {"name": a["borrowerName"], "totalMinor": 0, "books": set()})
        b["totalMinor"] += a["amountMinor"]
        b["books"].add(a["book"])
    eff = Effect()
    for bid, b in sorted(borrowers.items()):
        eff.nodes.append(node("Party", {"tenant": TENANT, "id": bid}, name=b["name"], partyType="Company",
                              source="oracle", sourceId=bid, version=1, **_times(latest, bid=bid), run=RUN))
    for a in sorted(latest, key=lambda a: a["facilityId"]):
        t = _times([a])
        eff.nodes.append(node("Account", {"tenant": TENANT, "id": a["facilityId"]}, source=f"oracle:{a['table']}",
                              sourceId=a["facilityId"], version=1, **t, run=RUN))
        eff.rels.append(rel("HOLDS", ("Party", {"tenant": TENANT, "id": a["borrowerId"]}),
                            ("Account", {"tenant": TENANT, "id": a["facilityId"]}),
                            {"tenant": TENANT, "source": f"oracle:{a['table']}",
                             "sourceId": f"{a['borrowerId']}>{a['facilityId']}", "version": 1}, **t, run=RUN))
    outcome = {"snapshots": summaries,
               "borrowers": {k: {"totalMinor": v["totalMinor"], "books": sorted(v["books"])}
                             for k, v in sorted(borrowers.items())},
               "borrowersSpanningBooks": sorted(k for k, v in borrowers.items() if len(v["books"]) > 1),
               "equivalence": equivalence, "rejected": rejected}
    return Exchange(normalized=normalized, effect=eff if eff.nodes else None, outcome=outcome)


def _times(rows: list[dict], bid: str | None = None) -> dict:
    d = min(a["asOfDate"] for a in rows if bid is None or a["borrowerId"] == bid)
    return {"observedAt": f"{d}T00:00:00Z", "effectiveFrom": f"{d}T00:00:00Z"}


# ---------- live ----------
def _sql_literal(v: str | None) -> str:
    return "NULL" if v is None else "'" + v.replace("'", "''") + "'"


def setup_sql(snapshot: dict) -> str:
    """DDL and inserts that recreate one fixture snapshot's table (types from its column metadata)."""
    cols = []
    for c in snapshot["columns"]:
        if c["typeName"] == "NUMBER":
            t = "NUMBER" if c["scale"] == -127 else f"NUMBER({c['precision']},{c['scale']})"
        elif c["typeName"] == "DATE":
            t = "DATE"
        else:
            t = f"{c['typeName']}({c['precision']})"
        cols.append(f"{c['name']} {t}")
    out = [f"CREATE TABLE {snapshot['table']} ({', '.join(cols)})"]
    for r in snapshot["rows"]:
        vals = []
        for c, v in zip(snapshot["columns"], r, strict=True):
            vals.append(v if c["typeName"] == "NUMBER" and v is not None
                        else f"DATE {_sql_literal(v)}" if c["typeName"] == "DATE" else _sql_literal(v))
        out.append(f"INSERT INTO {snapshot['table']} VALUES ({', '.join(vals)})")
    return ";\n".join(out) + ";\n"


def live_check(env) -> LiveResult:
    out = HERE / "live/out"
    out.mkdir(exist_ok=True)
    jar = out / "ojdbc11-23.26.4.0.0.jar"
    if not jar.is_file():
        env.run("mvn", "-q", "dependency:copy", f"-Dartifact={OJDBC}", f"-DoutputDirectory={out}", timeout=300)
    snap = parse((HERE / "fixtures/happy.jdbc.jsonl").read_bytes())[0]
    (out / "setup.sql").write_text(setup_sql(snap))
    port = env.port("oracle", 1521)
    url = f"jdbc:oracle:thin:@//127.0.0.1:{port}/FREEPDB1"
    r = subprocess.run(["java", "-cp", str(jar), str(HERE / "live/Snapshot.java"), url, "t72", "t72-dummy",
                        str(out / "setup.sql"), snap["table"], "FACILITY_ID"],
                       capture_output=True, text=True, timeout=300, check=False)
    if r.returncode != 0:
        raise RuntimeError(f"JDBC snapshot failed: {r.stderr[:700]} ... {r.stderr[-300:]}")
    m = re.search(r"Version (\d+(?:\.\d+)+)", r.stderr)
    version = m.group(1) if m else r.stderr.strip()[-200:]
    raw = r.stdout.strip().encode()
    return LiveResult(version=version, exchange=exchange(raw, "happy"),
                      detail={"scn": json.loads(raw)["scn"], "driver": OJDBC, "service": "FREEPDB1"})


CONTRACT = Contract(
    id="T72",
    source_format="Oracle JDBC snapshot (ResultSetMetaData columns and rows of a query AS OF SCN), JSON lines",
    ontology="core",
    cases=[Case("happy", "fixtures/happy.jdbc.jsonl",
                "One read-consistent snapshot of the facility table: NUMBER(18,2) amounts map exactly to minor units; "
                "borrower T72-B1 holds facilities in both the commercial and retail books."),
           Case("edge", "fixtures/edge.jdbc.jsonl",
                "README acceptance: two snapshots of the facility table at different SCNs have equal totals in "
                "total and per borrower although a facility moved book; a division table with an unconstrained "
                "NUMBER accepts 1500.5 and rejects 99.999 rather than rounding; a read without an SCN is rejected. "
                "Equality across SCNs of a live, busy production table needs that table; the fixture shows the check.")],
    exchange=exchange,
    live=Live(kind="service", version="23.26.4.0.0", check=live_check, compose="live/compose.yml",
              compare="normalized",
              note="gvenzl/oracle-free:23.26.4-slim-faststart (arm64 native, mem 2g); ojdbc11 23.26.4.0.0 over "
                   "JDBC; read back AS OF SCN. Version from DatabaseMetaData.getDatabaseProductVersion()."),
    activation="Grant a read-only user SELECT and FLASHBACK on the facility tables (or views); read each table AS OF "
               "one SCN taken at the start of the extract (DBMS_FLASHBACK.GET_SYSTEM_CHANGE_NUMBER) through ojdbc11, "
               "and write the snapshot in this format; compare totals with the previous SCN before loading.",
    upstream="Oracle Database 23ai Free 23.26.4; ojdbc11 23.26.4.0.0",
    license="Oracle Free Use Terms and Conditions (Database Free); ojdbc11 under the Oracle Free Use licence",
)
