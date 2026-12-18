"""T75 Snowflake: a scoped holdings view unloaded to staged Parquet → validated weights for the C pipeline (README T75).

Source: what an unload leaves behind, captured as one JSON document:
  copyInto  the result row of COPY INTO @stage/holdings/ FROM (SELECT PORTFOLIO, ISSUER, WEIGHT FROM <scoped view>)
            FILE_FORMAT = (TYPE = PARQUET) HEADER = TRUE: rows_unloaded, input_bytes, output_bytes
  list      the LIST @stage result: name, size, md5, last_modified (RFC 1123, as Snowflake prints it)
  files     each staged Parquet file (base64), as GET @stage would download it
  readAt    when the C pipeline read the stage
The Parquet files carry Snowflake's unload schema: upper-case column names, NUMBER(9,6) as decimal(9,6).

Normalized: one record per row read: file, portfolio, issuer (null when masked), weightBps (exact: weight × 10000 must
be an integer, never rounded), masked.
Effect: none (operational). The files feed the C pipeline; the outcome says whether this unload may be handed over:
per-portfolio weight sums, masked rows, expired or missing files, and whether every unloaded row was read.

README acceptance ("Check masking and staged file expiry"): a value a masking policy replaced (***MASKED***, or NULL)
is never loaded as an issuer: the row is kept as unattributed weight and the unload is not ready; a staged file older
than the pipeline's freshness window (24 h before readAt) is expired and not read; a file whose bytes do not match the
listed size is refused; rows read must equal rows_unloaded, otherwise the unload is incomplete.

Live: none here. Snowflake is a hosted service with no local edition; a check needs a Snowflake account, a warehouse
and credentials, which this reference implementation does not have (see live_blocker).
"""

from __future__ import annotations

import base64
import io
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from email.utils import parsedate_to_datetime

import pyarrow.parquet as pq

from adapters.contract import Case, Contract, Exchange

MASKS = {"***MASKED***", "****", "#####"}
FRESH = timedelta(hours=24)


def exchange(raw: bytes, case: str) -> Exchange:
    cap = json.loads(raw)
    read_at = datetime.fromisoformat(cap["readAt"])
    unloaded = sum(r["rows_unloaded"] for r in cap["copyInto"])
    files, normalized, masked, rejected = [], [], [], []
    for f in sorted(cap["list"], key=lambda x: x["name"]):
        mod = parsedate_to_datetime(f["last_modified"]).astimezone(UTC)
        entry = {"name": f["name"], "lastModified": mod.isoformat().replace("+00:00", "Z"), "rows": 0}
        data = cap["files"].get(f["name"])
        if read_at - mod > FRESH:
            entry["status"] = f"expired: staged {read_at - mod} before the read, over the 24 h window"
        elif data is None:
            entry["status"] = "missing: listed but not downloadable"
        elif len(base64.b64decode(data)) != f["size"]:
            entry["status"] = "refused: bytes differ from the listed size"
        else:
            t = pq.read_table(io.BytesIO(base64.b64decode(data)), use_threads=False)
            for r in t.to_pylist():
                w = Decimal(r["WEIGHT"]) * 10000
                iss = r["ISSUER"]
                is_masked = iss is None or iss in MASKS
                if w != w.to_integral_value():
                    rejected.append({"file": f["name"], "portfolio": r["PORTFOLIO"],
                                     "reason": f"weight {r['WEIGHT']} is not a whole number of basis points"})
                    continue
                rec = {"file": f["name"], "portfolio": r["PORTFOLIO"], "issuer": None if is_masked else iss,
                       "weightBps": int(w), "masked": is_masked}
                normalized.append(rec)
                if is_masked:
                    masked.append({"file": f["name"], "portfolio": r["PORTFOLIO"], "weightBps": int(w)})
                entry["rows"] += 1
            entry["status"] = "read"
        files.append(entry)
    normalized.sort(key=lambda r: (r["portfolio"], r["issuer"] or "", r["file"], r["weightBps"]))
    pf: dict[str, dict] = {}
    for r in normalized:
        p = pf.setdefault(r["portfolio"], {"weightBps": 0, "issuers": 0, "unattributedBps": 0})
        p["weightBps"] += r["weightBps"]
        if r["masked"]:
            p["unattributedBps"] += r["weightBps"]
        else:
            p["issuers"] += 1
    read = sum(f["rows"] for f in files)
    problems = []
    if read != unloaded:
        problems.append(f"incomplete: {read} of {unloaded} unloaded rows read")
    if masked:
        problems.append(f"{len(masked)} masked issuer value(s): unload ran under a role the masking policy hides")
    problems += [f"{f['name']}: {f['status']}" for f in files if f["status"] != "read"]
    problems += [f"portfolio {k} weights sum to {v['weightBps']} bps, not 10000" for k, v in sorted(pf.items())
                 if v["weightBps"] != 10000]
    outcome = {"files": files, "rowsUnloaded": unloaded, "rowsRead": read, "masked": masked, "rejected": rejected,
               "portfolios": dict(sorted(pf.items())), "problems": problems, "readyForPipeline": not problems}
    return Exchange(normalized=normalized, effect=None, outcome=outcome)


CONTRACT = Contract(
    id="T75",
    source_format="Snowflake unload: COPY INTO @stage result, LIST @stage rows and the staged Parquet files (JSON "
                  "capture)",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.unload.json",
                "One fresh staged Parquet file from the scoped holdings view: four rows, decimal(9,6) weights map "
                "exactly to basis points, each portfolio sums to 10000 bps, rows read equal rows_unloaded: ready."),
           Case("edge", "fixtures/edge.unload.json",
                "README acceptance: one issuer was masked by a masking policy (unattributed 3000 bps, never loaded "
                "as an issuer) and the second file was staged three days before the read (expired, not read), so "
                "3 of 4 unloaded rows are read and the unload is not handed to the C pipeline. The masking policy "
                "and stage retention themselves live in a Snowflake account and are not exercised here.")],
    exchange=exchange,
    live=None,
    live_blocker="Snowflake is a hosted service with no local or container edition; a live check needs a Snowflake "
                 "account (trial or paid), a warehouse, a role with the masking policy and an internal stage, and "
                 "credentials. None are available to this reference implementation, and creating an account is out of scope. The "
                 "contract covers the unload's result format (COPY INTO result, LIST rows, Parquet with Snowflake's "
                 "unload schema) only.",
    activation="Grant a role SELECT on the scoped holdings view and WRITE on an internal stage; run COPY INTO "
               "@stage/holdings/ FROM (SELECT PORTFOLIO, ISSUER, WEIGHT FROM <view>) FILE_FORMAT = (TYPE = PARQUET) "
               "HEADER = TRUE, then LIST and GET the files and capture them with the COPY result in this format "
               "(snowflake-connector-python or SnowSQL). Run under the role the C pipeline is entitled to.",
    upstream="Snowflake unload to internal stage, Parquet (as documented in 2026); no product version was available "
             "to check",
    license="Snowflake: proprietary SaaS (commercial terms)",
)
