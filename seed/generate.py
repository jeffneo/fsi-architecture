"""Deterministic seed generator.

Expands the fixture sources in seed/fixtures into full record envelopes and writes one CSV per
ontology data source table to seed/out/<run>/, plus manifest.json with counts and SHA-256 checksums.

Scale tiny builds the golden fixtures. Scale standard (seed/standard.py, architecture D) builds 180 days of payment history
in its own run; large is standard times 10, and --multiplier scales either. Standard and large write their injected
truth to seed/out/<run>/truth/ with its own checksums in manifest.json under "truth": the loader never reads it.

Usage: python -m seed.generate --run demo42 --seed 42 --scale tiny [--fixtures tiny,e-research,f-pricing,g-ontology]
       python -m seed.generate --run std42 --seed 42 --scale standard [--multiplier 0.1]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
from pathlib import Path

from graph.connection import assert_run_id
from graph.ontology import Ontology
from seed.chunking import chunk_id, content_hash, mentions, paragraphs

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "seed/fixtures"
OUT = ROOT / "seed/out"
DEFAULT_FIXTURES = ("tiny", "e-research", "f-pricing", "g-ontology")
ALL_FIXTURES = ("tiny", "b-correction", "b-adverse", "c-adverse", "e-research", "f-pricing", "g-ontology")
GENERATOR_VERSION = "0.1.0"


def _read_csv(path: Path) -> list[dict]:
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def _json(path: Path):
    return json.loads(path.read_text())


class Tables:
    """Accumulates rows per table, filling the envelope and checking columns against the ontology."""

    def __init__(self, onto: Ontology, run: str):
        self.onto, self.run = onto, run
        self.rows: dict[str, list[dict]] = {t: [] for t in onto.tables}
        self.defaults = _json(FIXTURES / "tiny/narrative.json")["defaults"]

    def add(self, table: str, *, tenant: str, source: str, sourceId: str, version: int | None = None,
            observedAt: str | None = None, effectiveFrom: str | None = None, effectiveTo: str | None = None,
            **fields):
        cols = [c["name"] for c in self.onto.tables[table]["columns"]]
        row = {
            "tenant": tenant, "source": source, "sourceId": sourceId,
            "version": version if version is not None else self.defaults["version"],
            "observedAt": observedAt or self.defaults["observedAt"],
            "effectiveFrom": effectiveFrom or self.defaults["effectiveFrom"],
            "effectiveTo": effectiveTo, "run": self.run, **fields,
        }
        unknown = set(row) - set(cols)
        if unknown:
            raise KeyError(f"table {table}: columns not declared in the ontology: {sorted(unknown)}")
        self.rows[table].append({c: row.get(c) for c in cols})


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def build(run: str, fixtures: tuple[str, ...]) -> Tables:
    onto = Ontology.load().validate()
    t = Tables(onto, run)
    if "tiny" in fixtures:
        _tiny(t)
    if "b-correction" in fixtures:
        if "tiny" not in fixtures:
            raise ValueError("b-correction applies on top of tiny")
        _b_correction(t)
    if "b-adverse" in fixtures:
        _b_adverse(t)
    if "c-adverse" in fixtures:
        _c_adverse(t)
    if "e-research" in fixtures:
        if "tiny" not in fixtures:
            raise ValueError("e-research applies on top of tiny")
        _e_research(t)
    if "f-pricing" in fixtures:
        _f_pricing(t)
    # Business definitions are reference data every control and exposure question needs (architecture G): load them for
    # every tenant in the run, and for the fixture's tenant when g-ontology is asked for by name.
    tenants = {r["tenant"] for table, rows in t.rows.items() if table != "ontology_versions" for r in rows
               if r.get("tenant")}
    if "g-ontology" in fixtures:
        tenants.add(_json(FIXTURES / "g-ontology/versions.json")["tenant"])
    if tenants:
        _g_ontology(t, sorted(tenants))
    for rows in t.rows.values():
        rows.sort(key=lambda r: tuple(_cell(r[c]) for c in ("tenant", "source", "sourceId", "version")))
    return t


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def _documents(t: Tables, pages: list[dict], default_tenant: str, parties: dict[str, dict[str, str]]) -> None:
    """One Document per docId, one Chunk per paragraph of each page (seed.chunking: exact offsets into the page text,
    SHA-256 of the chunk text), and a MENTIONS row for each registered party name the chunk contains. Documents are
    observed and effective at publication."""
    seen = set()
    for pg in pages:
        n = pg.get("tenant", default_tenant)
        at = f"{pg['published']}T00:00:00Z"
        if (n, pg["docId"]) not in seen:
            seen.add((n, pg["docId"]))
            t.add("documents", tenant=n, source="docstore", sourceId=pg["docId"], observedAt=at, effectiveFrom=at,
                  id=pg["docId"], scope=pg["scope"], published=pg["published"])
        for i, (start, end, text) in enumerate(paragraphs(pg["text"]), start=1):
            cid = chunk_id(pg["docId"], pg["page"], i)
            t.add("chunks", tenant=n, source="docstore", sourceId=cid, observedAt=at, effectiveFrom=at, id=cid,
                  documentId=pg["docId"], page=pg["page"], paragraph=i, text=text, offsetStart=start,
                  offsetEnd=end, contentHash=content_hash(text), scope=pg["scope"], published=pg["published"])
            for pid in mentions(text, parties.get(n, {})):
                t.add("chunk_mentions", tenant=n, source="docstore", sourceId=f"{cid}>{pid}", observedAt=at,
                      effectiveFrom=at, chunkId=cid, partyId=pid)


def _e_research(t: Tables) -> None:
    """Architecture E research corpus on top of tiny (README E): filings for direct questions, a near-miss name, a filing
    published after the cutoff, a fraud-scope note, a hostile instruction inside a research document, and a document in
    tenant X. It adds documents only; no other architecture's golden answer reads them."""
    parties = {"N": {p["partyId"]: p["name"] for p in _read_csv(FIXTURES / "tiny/parties.csv")}}
    _documents(t, _jsonl(FIXTURES / "e-research/documents.jsonl"), "N", parties)


def _tiny(t: Tables) -> None:
    d = FIXTURES / "tiny"
    nar = _json(d / "narrative.json")
    n = nar["tenant"]
    for p in _read_csv(d / "parties.csv"):
        t.add("parties", tenant=n, source="registry", sourceId=p["partyId"], id=p["partyId"], name=p["name"],
              partyType=p["type"])
    # documents and chunks: observed and effective at publication (narrative.documentObservedAtPublished)
    parties = {p["partyId"]: p["name"] for p in _read_csv(d / "parties.csv")}
    _documents(t, _jsonl(d / "documents.jsonl"), n, {n: parties})
    pages = {x["docId"]: x["page"] for x in _jsonl(d / "documents.jsonl")}
    for o in _read_csv(d / "ownership.csv"):
        link = f"{o['ownerId']}-{o['ownedId']}"
        t.add("ownership", tenant=n, source="registry", sourceId=link, id=link, ownerId=o["ownerId"],
              ownedId=o["ownedId"], stakeBps=int(o["stakeBps"]), verifiedControl=o["verifiedControl"] == "true",
              docId=o["docId"] or None, chunkId=chunk_id(o["docId"], pages[o["docId"]], 1) if o["docId"] else None)
    accounts, devices = set(), {}
    for obs in _read_csv(d / "device_observations.csv"):
        accounts.add(obs["accountId"])
        devices[obs["deviceId"]] = obs["shared"] == "true"
        sid = f"{obs['accountId']}:{obs['deviceId']}:{obs['seenAt']}"
        t.add("device_use", tenant=n, source="device-intel", sourceId=sid, observedAt=obs["seenAt"],
              effectiveFrom=obs["seenAt"], accountId=obs["accountId"], deviceId=obs["deviceId"], seenAt=obs["seenAt"])
    pay = _json(d / "payment_e7.json")
    accounts.update({pay["payer"], pay["payee"]})
    for h in nar["holders"]:
        accounts.add(h["accountId"])
        t.add("holds", tenant=n, source="kyc", sourceId=f"{h['partyId']}:{h['accountId']}", partyId=h["partyId"],
              accountId=h["accountId"])
    for c in nar["cases"]:
        accounts.add(c["accountId"])
        at = c["confirmedAt"]
        t.add("cases", tenant=n, source="case-mgmt", sourceId=c["caseId"], observedAt=at, effectiveFrom=at,
              id=c["caseId"], confirmedAt=at)
        t.add("confirmations", tenant=n, source="case-mgmt", sourceId=c["caseId"], observedAt=at, effectiveFrom=at,
              accountId=c["accountId"], caseId=c["caseId"], knownAt=at)
    for a in sorted(accounts):
        t.add("accounts", tenant=n, source="ledger", sourceId=a, id=a)
    for dev, shared in sorted(devices.items()):
        t.add("devices", tenant=n, source="device-intel", sourceId=dev, id=dev, shared=shared)
    t.add("payments", tenant=pay["tenant"], source=pay["source"], sourceId=pay["sourceId"], version=pay["version"],
          observedAt=pay["observedAt"], effectiveFrom=pay["effectiveFrom"], id=pay["sourceId"], eventId=pay["eventId"],
          type=pay["type"], amountMinor=pay["amountMinor"], currency=pay["currency"], payerId=pay["payer"],
          payeeId=pay["payee"])
    snaps = {s["snapshotId"]: s for s in nar["snapshots"]}
    securities, portfolios = {}, set()
    for h in _read_csv(d / "holdings.csv"):
        snap = snaps[h["snapshot"]]["publishedAt"]
        securities[h["security"]] = h["issuer"]
        portfolios.add(h["portfolio"])
        pid = f"{h['snapshot']}:{h['portfolio']}:{h['security']}"
        t.add("positions", tenant=n, source="holdings", sourceId=pid, observedAt=snap, effectiveFrom=snap, id=pid,
              portfolioId=h["portfolio"], securityId=h["security"], snapshotId=h["snapshot"],
              marketValueMinor=int(h["marketValueMinor"]), currency=h["currency"])
    for s, issuer in sorted(securities.items()):
        t.add("securities", tenant=n, source="holdings", sourceId=s, id=s, issuerId=issuer)
    for p in sorted(portfolios):
        t.add("portfolios", tenant=n, source="holdings", sourceId=p, id=p)
    for s in snaps.values():
        t.add("snapshots", tenant=n, source="holdings", sourceId=s["snapshotId"], observedAt=s["publishedAt"],
              effectiveFrom=s["publishedAt"], id=s["snapshotId"], publishedAt=s["publishedAt"])
    x = nar["decoy"]
    t.add("accounts", tenant=x["tenant"], source="ledger", sourceId=x["accountId"], id=x["accountId"])
    t.add("devices", tenant=x["tenant"], source="device-intel", sourceId=x["deviceId"], id=x["deviceId"], shared=False)
    t.add("device_use", tenant=x["tenant"], source="device-intel", sourceId=f"{x['accountId']}:{x['deviceId']}:{x['seenAt']}",
          observedAt=x["seenAt"], effectiveFrom=x["seenAt"], accountId=x["accountId"], deviceId=x["deviceId"],
          seenAt=x["seenAt"])


def _b_correction(t: Tables) -> None:
    fx = _json(FIXTURES / "b-correction/ownership.json")
    for r in fx["records"]:
        link = f"{r['ownerId']}-{r['ownedId']}"
        t.add("ownership", tenant=fx["tenant"], source="registry", sourceId=link, version=r["version"],
              observedAt=r["observedAt"], effectiveFrom=r["effectiveFrom"], id=link, ownerId=r["ownerId"],
              ownedId=r["ownedId"], stakeBps=r["stakeBps"], verifiedControl=r["verifiedControl"], docId=r["docId"],
              supersedesDocId=r["supersedesDocId"], chunkId=None, prevVersion=r["version"] - 1)


def _b_adverse(t: Tables) -> None:
    fx = _json(FIXTURES / "b-adverse/fixture.json")
    n = fx["tenant"]
    for p in fx["parties"]:
        t.add("parties", tenant=n, source="registry", sourceId=p["partyId"], id=p["partyId"], name=p["name"],
              partyType=p["type"])
    for o in fx["ownership"]:
        link = f"{o['ownerId']}-{o['ownedId']}"
        t.add("ownership", tenant=n, source="registry", sourceId=link, id=link, ownerId=o["ownerId"],
              ownedId=o["ownedId"], stakeBps=o["stakeBps"], verifiedControl=o["verifiedControl"])


def _c_adverse(t: Tables) -> None:
    fx = _json(FIXTURES / "c-adverse/fixture.json")
    n = fx["tenant"]
    for p in fx["parties"]:
        t.add("parties", tenant=n, source="registry", sourceId=p["partyId"], id=p["partyId"], name=p["name"],
              partyType=p["type"])
    for o in fx["ownership"]:
        link = f"{o['ownerId']}-{o['ownedId']}"
        t.add("ownership", tenant=n, source="registry", sourceId=link, id=link, ownerId=o["ownerId"],
              ownedId=o["ownedId"], stakeBps=o["stakeBps"], verifiedControl=o["verifiedControl"])
    snaps = {s["snapshotId"]: s["publishedAt"] for s in fx["snapshots"]}
    for sid, at in snaps.items():
        t.add("snapshots", tenant=n, source="holdings", sourceId=sid, observedAt=at, effectiveFrom=at, id=sid,
              publishedAt=at)
    for s in fx["securities"]:
        t.add("securities", tenant=n, source="holdings", sourceId=s["securityId"], id=s["securityId"],
              issuerId=s["issuerId"])
    for p in sorted({h["portfolio"] for h in fx["holdings"]}):
        t.add("portfolios", tenant=n, source="holdings", sourceId=p, id=p)
    for h in fx["holdings"]:
        at = snaps[h["snapshot"]]
        pid = f"{h['snapshot']}:{h['portfolio']}:{h['security']}"
        t.add("positions", tenant=n, source="holdings", sourceId=pid, observedAt=at, effectiveFrom=at, id=pid,
              portfolioId=h["portfolio"], securityId=h["security"], snapshotId=h["snapshot"],
              marketValueMinor=h["marketValueMinor"], currency=h["currency"])


def _f_pricing(t: Tables) -> None:
    fx = _json(FIXTURES / "f-pricing/fixture.json")
    n = fx["tenant"]
    sec, snap = fx["security"], fx["snapshot"]
    t.add("securities", tenant=n, source="holdings", sourceId=sec["securityId"], id=sec["securityId"],
          issuerId=sec["issuerId"])
    for p in fx["portfolios"]:
        t.add("portfolios", tenant=n, source="holdings", sourceId=p, id=p)
    at = snap["publishedAt"]
    t.add("snapshots", tenant=n, source="holdings", sourceId=snap["snapshotId"], observedAt=at, effectiveFrom=at,
          id=snap["snapshotId"], publishedAt=at)
    for pos in fx["positions"]:
        pid = f"{snap['snapshotId']}:{pos['portfolio']}:{sec['securityId']}"
        t.add("positions", tenant=n, source="holdings", sourceId=pid, observedAt=at, effectiveFrom=at, id=pid,
              portfolioId=pos["portfolio"], securityId=sec["securityId"], snapshotId=snap["snapshotId"],
              units=pos["units"], currency="USD")
    for pr in fx["prices"]:
        t.add("prices", tenant=n, source="pricing", sourceId=pr["priceId"], version=pr["version"],
              observedAt=pr["observedAt"], effectiveFrom=pr["effectiveFrom"], id=pr["priceId"],
              securityId=sec["securityId"], datasetId="prices_eod", priceMinor=pr["priceMinor"],
              priceScale=pr["priceScale"], currency=pr["currency"],
              prevVersion=pr["version"] - 1 if pr["version"] > 1 else None)
    for ca in fx["clientAccounts"]:
        t.add("client_accounts", tenant=n, source="crm", sourceId=ca["clientAccountId"], id=ca["clientAccountId"])
        t.add("backs", tenant=n, source="crm", sourceId=f"{ca['portfolio']}:{ca['clientAccountId']}",
              portfolioId=ca["portfolio"], clientAccountId=ca["clientAccountId"], shareBps=ca["shareBps"])
    for tm in fx["teams"]:
        t.add("teams", tenant=n, source="catalog", sourceId=tm["teamId"], id=tm["teamId"], name=tm["name"])
    for ds in fx["datasets"]:
        t.add("datasets", tenant=n, source="catalog", sourceId=ds["datasetId"], id=ds["datasetId"],
              name=ds["datasetId"], ownerTeamId=ds["ownerTeamId"])
    for pl in fx["pipelines"]:
        t.add("pipelines", tenant=n, source="catalog", sourceId=pl["pipelineId"], id=pl["pipelineId"],
              name=pl["pipelineId"])
        for ds in pl["inputs"]:
            t.add("pipeline_inputs", tenant=n, source="catalog", sourceId=f"{ds}>{pl['pipelineId']}", datasetId=ds,
                  pipelineId=pl["pipelineId"])
        for ds in pl["outputs"]:
            t.add("pipeline_outputs", tenant=n, source="catalog", sourceId=f"{pl['pipelineId']}>{ds}",
                  pipelineId=pl["pipelineId"], datasetId=ds)
    for r in fx["reports"]:
        t.add("reports", tenant=n, source="catalog", sourceId=r["reportId"], id=r["reportId"], name=r["name"],
              ownerTeamId=r["ownerTeamId"])
        for ds in r["feeds"]:
            t.add("report_feeds", tenant=n, source="catalog", sourceId=f"{ds}>{r['reportId']}", datasetId=ds,
                  reportId=r["reportId"])
        for p in r["coversPortfolios"]:
            t.add("report_portfolios", tenant=n, source="catalog", sourceId=f"{r['reportId']}>{p}",
                  reportId=r["reportId"], portfolioId=p)
        for c in r["coversClientAccounts"]:
            t.add("report_clients", tenant=n, source="catalog", sourceId=f"{r['reportId']}>{c}",
                  reportId=r["reportId"], clientAccountId=c)
    for pr in fx["principals"]:
        t.add("principals", tenant=n, source="openfga", sourceId=pr["principalId"], id=pr["principalId"],
              principalType=pr["principalType"])
    ptype = {pr["principalId"]: pr["principalType"] for pr in fx["principals"]}
    for tu in fx["fgaTuples"]:
        table = "fga_tuples_portfolio" if tu["objectType"] == "portfolio" else "fga_tuples_principal"
        t.add(table, tenant=n, source="openfga", sourceId=fga_key(tu, ptype), observedAt=tu["writtenAt"],
              effectiveFrom=tu["writtenAt"], effectiveTo=tu.get("deletedAt"), subjectId=tu["subject"],
              objectId=tu["object"], relation=tu["relation"], subjectRelation=tu.get("subjectRelation"),
              modelId=fx["fgaModelId"], writtenAt=tu["writtenAt"], deletedAt=tu.get("deletedAt"),
              delegatedBy=tu.get("delegatedBy"))


def fga_key(tu: dict, ptype: dict[str, str]) -> str:
    """The OpenFGA tuple key (user, relation, object) as one string: the source ID of a copied tuple, identical whether
    the row comes from the fixture or from reading OpenFGA back (adapters/T80_openfga)."""
    user = f"{ptype[tu['subject']]}:{tu['subject']}" + (f"#{tu['subjectRelation']}" if tu.get("subjectRelation") else "")
    obj = f"portfolio:{tu['object']}" if tu["objectType"] == "portfolio" else f"{ptype[tu['object']]}:{tu['object']}"
    return f"{user}|{tu['relation']}|{obj}"


def _g_ontology(t: Tables, tenants: list[str]) -> None:
    """Load each business definition from its Ossie documents (contracts/ossie) through the T82 bridge: the rule,
    threshold, status and content hash come from the documents; the fixture supplies the dates."""
    from adapters.T82_ossie import bridge

    fx = _json(FIXTURES / "g-ontology/versions.json")
    defs = bridge.definitions_doc()["versions"]
    for tenant in tenants:
        for v in fx["versions"]:
            _definition_row(t, tenant, v, defs[v["ontologyVersion"]])


def _definition_row(t: Tables, tenant: str, v: dict, d: dict) -> None:
    t.add("ontology_versions", tenant=tenant, source="ontology", sourceId=d["definitionId"],
          observedAt=v["observedAt"], effectiveFrom=v["effectiveFrom"], id=d["definitionId"],
          ontologyId=d["ontologyId"], ontologyVersion=d["version"], controlRule=d["controlRule"],
          thresholdBps=d["thresholdBps"], status=d["status"], approvedBy=d["approvedBy"],
          proposedBy=d["proposedBy"], summary=d["summary"], controlExpression=d["controlExpression"],
          contentHash=d["contentHash"])


def render(t: Tables) -> dict[str, bytes]:
    files = {}
    for table, rows in t.rows.items():
        cols = [c["name"] for c in t.onto.tables[table]["columns"]]
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(cols)
        for r in rows:
            w.writerow([_cell(r[c]) for c in cols])
        files[f"{table}.csv"] = buf.getvalue().encode()
    return files


def manifest(run: str, seed: int, scale: str, fixtures: tuple[str, ...], files: dict[str, bytes]) -> dict:
    sums = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}
    rows = {name: data.count(b"\n") - 1 for name, data in sorted(files.items())}
    combined = hashlib.sha256("".join(f"{k}:{v}\n" for k, v in sums.items()).encode()).hexdigest()
    return {"generator": GENERATOR_VERSION, "run": run, "seed": seed, "scale": scale, "fixtures": list(fixtures),
            "rows": rows, "sha256": sums, "combinedSha256": combined}


SCALES = {"tiny": None, "standard": 1.0, "large": 10.0}


def generate(run: str, seed: int = 42, scale: str = "tiny", fixtures: tuple[str, ...] = DEFAULT_FIXTURES,
             write: bool = True, multiplier: float = 1.0) -> dict:
    assert_run_id(run)
    if scale not in SCALES:
        raise ValueError(f"scale {scale!r}: choose from {sorted(SCALES)}")
    truth: dict[str, bytes] = {}
    if scale == "tiny":
        unknown = set(fixtures) - set(ALL_FIXTURES)
        if unknown:
            raise ValueError(f"unknown fixtures {sorted(unknown)}; choose from {ALL_FIXTURES}")
        fixtures = tuple(f for f in ALL_FIXTURES if f in fixtures)
        files = render(build(run, fixtures))
    else:
        from seed.standard import build_standard

        t = Tables(Ontology.load().validate(), run)
        truth = build_standard(t, seed, SCALES[scale] * multiplier)
        for rows in t.rows.values():
            rows.sort(key=lambda r: tuple(_cell(r[c]) for c in ("tenant", "source", "sourceId", "version")))
        files, fixtures = render(t), ()
    man = manifest(run, seed, scale, fixtures, files)
    if truth:
        man["multiplier"] = multiplier
        g = json.loads(truth["generator.json"])  # the public calendar only; the rest stays in the truth store
        man["history"] = {k: g[k] for k in ("tenant", "start", "days", "labelHorizonDays")}
        man["truth"] = {"store": "truth/", "note": "evaluation only: never loaded, never a model input",
                        "sha256": {n: hashlib.sha256(d).hexdigest() for n, d in sorted(truth.items())}}
    if write:
        out = OUT / run
        out.mkdir(parents=True, exist_ok=True)
        for old in out.glob("*.csv"):
            old.unlink()
        for name, data in files.items():
            (out / name).write_bytes(data)
        tdir = out / "truth"
        if tdir.exists():
            for old in tdir.iterdir():
                old.unlink()
        if truth:
            tdir.mkdir(exist_ok=True)
            for name, data in truth.items():
                (tdir / name).write_bytes(data)
        (out / "manifest.json").write_text(json.dumps(man, indent=2) + "\n")
    return man


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--scale", default="tiny")
    ap.add_argument("--fixtures", default=",".join(DEFAULT_FIXTURES))
    ap.add_argument("--multiplier", type=float, default=1.0)
    a = ap.parse_args(argv)
    try:
        man = generate(a.run, a.seed, a.scale, tuple(x for x in a.fixtures.split(",") if x), multiplier=a.multiplier)
    except (NotImplementedError, ValueError) as e:
        print(f"generate: {e}", file=sys.stderr)
        return 2
    total = sum(man["rows"].values())
    print(f"generate: run {man['run']} scale {man['scale']} fixtures {','.join(man['fixtures'])}: "
          f"{total} rows in {len(man['rows'])} tables, sha256 {man['combinedSha256'][:16]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
