"""T73 IBM Db2: an approved account extract (JDBC) with padded CHAR keys → mainframe accounts and holders (README T73).

Source: Db2 JDBC extracts, one per JSON line: {"table", "sourceCcsid", "extractedAt", "columns", "rows"}. Column
metadata is ResultSetMetaData's plus the column's CCSID from SYSCAT.COLUMNS. The account key ACCT_KEY is CHAR(n) FOR
BIT DATA (CCSID 65535): the driver does no code-page conversion, so the extract carries its bytes as hex, exactly as
stored, with EBCDIC blank (0x40) padding; other character columns arrive converted by the driver (CHAR padded with
spaces); DECIMAL(p,s) values arrive as BigDecimal.toPlainString().

Normalized: one record per accepted row: table, accountId (the key decoded with the source CCSID, trailing blanks
removed), originalKeyHex (the key exactly as stored: "preserve original keys during normalization"), holderId,
holderName, balanceMinor (DECIMAL scale mapped explicitly through Decimal), currency.

Effect (core): Party per holder (Company), Account per account key, HOLDS holder → account.

README acceptance ("Check code page and padding collisions before merging"):
  code page  a key whose bytes decode differently under EBCDIC CCSID 37 and 500 (the variant characters: 0x4A is
             '¢' in 37 and '[' in 500, likewise ! | ¬ ] ^) depends on which code page the source really used: it is
             rejected until that is confirmed, never merged under a guessed decoding
  padding    keys from different extracts that differ only in trailing blanks (CHAR padding against VARCHAR)
             normalize to the same account ID; with the same holder and balance they are one account (merged, both
             original keys kept), with different attributes they are a collision and both are held back
Before merging means: the outcome lists every rejection and collision; nothing rejected reaches the effect.

Live: none here (see live_blocker): IBM publishes the Db2 Community Edition image for linux/amd64, ppc64le and s390x
only, and the engine needs a privileged container.
"""

from __future__ import annotations

import json
from decimal import Decimal

from adapters.contract import Case, Contract, Effect, Exchange, node, rel

RUN = "x-t73"
TENANT = "N"
CODEC = {37: "cp037", 500: "cp500", 1140: "cp1140", 273: "cp273"}
DIGITS = {"USD": 2, "EUR": 2, "GBP": 2}


def parse(raw: bytes) -> list[dict]:
    return [json.loads(line) for line in raw.decode().splitlines() if line.strip()]


def exchange(raw: bytes, case: str) -> Exchange:
    rows, rejected = [], []
    for ex in parse(raw):
        names = [c["name"] for c in ex["columns"]]
        bal = next(c for c in ex["columns"] if c["name"] == "BALANCE")
        codec = CODEC.get(ex["sourceCcsid"])
        for r in ex["rows"]:
            v = dict(zip(names, r, strict=True))
            orig = v["ACCT_KEY"]
            if codec is None:
                rejected.append({"table": ex["table"], "originalKeyHex": orig,
                                 "reason": f"unknown source CCSID {ex['sourceCcsid']}"})
                continue
            b = bytes.fromhex(orig)
            text = b.decode(codec)
            if b.decode("cp037") != b.decode("cp500"):
                rejected.append({"table": ex["table"], "originalKeyHex": orig,
                                 "reason": f"code page: key reads {b.decode('cp037').rstrip()!r} in CCSID 37 and "
                                           f"{b.decode('cp500').rstrip()!r} in CCSID 500; confirm the source CCSID "
                                           "before merging"})
                continue
            cur = v["CURRENCY"].rstrip()
            minor = Decimal(v["BALANCE"]).scaleb(DIGITS[cur])
            if bal["typeName"] != "DECIMAL" or bal["scale"] > DIGITS[cur] or minor != minor.to_integral_value():
                rejected.append({"table": ex["table"], "originalKeyHex": orig,
                                 "reason": f"BALANCE {v['BALANCE']} does not map exactly to {cur} minor units"})
                continue
            rows.append({"table": ex["table"], "accountId": text.rstrip(" "), "originalKeyHex": orig,
                         "holderId": v["HOLDER_ID"].rstrip(), "holderName": v["HOLDER_NAME"].rstrip(),
                         "balanceMinor": int(minor), "currency": cur, "_at": ex["extractedAt"]})
    by_id: dict[str, list[dict]] = {}
    for r in rows:
        by_id.setdefault(r["accountId"], []).append(r)
    accepted, merged, collisions = [], [], []
    for aid, rs in sorted(by_id.items()):
        attrs = {(r["holderId"], r["balanceMinor"], r["currency"]) for r in rs}
        if len(attrs) > 1:
            collisions.append({"accountId": aid, "originalKeys": sorted(f"{r['table']}:{r['originalKeyHex']}"
                                                                         for r in rs),
                               "reason": "keys differ only in padding but the records disagree (holder, balance)"})
            continue
        if len(rs) > 1:
            merged.append({"accountId": aid, "originalKeys": sorted(f"{r['table']}:{r['originalKeyHex']}"
                                                                     for r in rs)})
        accepted += rs
    normalized = sorted(({k: v for k, v in r.items() if k != "_at"} for r in accepted),
                        key=lambda r: (r["accountId"], r["table"]))
    eff = Effect()
    holders: dict[str, dict] = {}
    for r in accepted:
        holders.setdefault(r["holderId"], {"name": r["holderName"], "at": r["_at"]})
    for hid, h in sorted(holders.items()):
        eff.nodes.append(node("Party", {"tenant": TENANT, "id": hid}, name=h["name"], partyType="Company",
                              source="db2", sourceId=hid, version=1, observedAt=h["at"], effectiveFrom=h["at"],
                              run=RUN))
    seen = {}
    for r in sorted(accepted, key=lambda r: (r["accountId"], r["table"])):
        seen.setdefault(r["accountId"], r)
    for aid, r in sorted(seen.items()):
        eff.nodes.append(node("Account", {"tenant": TENANT, "id": aid}, source=f"db2:{r['table']}",
                              sourceId=r["originalKeyHex"], version=1, observedAt=r["_at"], effectiveFrom=r["_at"],
                              run=RUN))
        eff.rels.append(rel("HOLDS", ("Party", {"tenant": TENANT, "id": r["holderId"]}),
                            ("Account", {"tenant": TENANT, "id": aid}),
                            {"tenant": TENANT, "source": "db2", "sourceId": f"{r['holderId']}>{aid}", "version": 1},
                            observedAt=r["_at"], effectiveFrom=r["_at"], run=RUN))
    outcome = {"rowsRead": len(rows) + len(rejected), "accounts": len(seen), "merged": merged,
               "collisions": collisions, "rejected": rejected,
               "totalMinor": sum(r["balanceMinor"] for r in seen.values())}
    return Exchange(normalized=normalized, effect=eff if eff.nodes else None, outcome=outcome)


CONTRACT = Contract(
    id="T73",
    source_format="Db2 JDBC extract: ResultSetMetaData columns with CCSIDs, CHAR FOR BIT DATA keys as hex, DECIMAL "
                  "as plain strings (JSON lines)",
    ontology="core",
    cases=[Case("happy", "fixtures/happy.jdbc.jsonl",
                "One approved extract (CCSID 37): blank-padded CHAR(12) keys decode and trim to account IDs while the "
                "stored bytes are kept; DECIMAL(15,2) balances map exactly to minor units; holder T73-H1 holds two "
                "accounts."),
           Case("edge", "fixtures/edge.jdbc.jsonl",
                "README acceptance: a key containing byte 0x4A (CCSID 37 '¢', CCSID 500 '[') is rejected until the "
                "code page is confirmed; T73-A4 appears padded in CHAR and unpadded in a VARCHAR legacy table with "
                "the same holder and balance (merged, both original keys kept); T73-A5 does the same with a "
                "different holder (a padding collision: held back from the merge). Conversion by a real Db2 driver "
                "from a real EBCDIC system is not exercised here.")],
    exchange=exchange,
    live=None,
    live_blocker="Not attempted to run: IBM's Db2 Community Edition image (icr.io/db2_community/db2, checked "
                 "12.1.4.0 with docker manifest inspect) is published for linux/amd64, linux/ppc64le and "
                 "linux/s390x only, with no arm64 build. This machine is Apple silicon (arm64), so the image would "
                 "run under emulation, and Db2 also needs a --privileged container and several GB of memory for "
                 "instance creation. A live check needs an x86_64 host (or a Db2 for z/OS or LUW test system) with "
                 "the IBM JDBC driver (com.ibm.db2:jcc from Maven Central).",
    activation="Read the approved extract view with the IBM Data Server Driver for JDBC (com.ibm.db2:jcc), keeping "
               "the key column FOR BIT DATA (or CAST AS CHAR(n) FOR BIT DATA) so the original bytes survive; record "
               "the source CCSID from SYSCAT.COLUMNS / SYSIBM.SYSCOLUMNS and write this format.",
    upstream="Db2 12.1 (LUW) JDBC metadata conventions; EBCDIC CCSID 37/500",
    license="IBM Db2: proprietary (Community Edition under IBM's terms); IBM JDBC driver under IBM licence",
)
