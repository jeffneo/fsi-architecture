"""Scenario comparators on Neo4j (README M8: "Every scenario has a fixture, comparator and owner").

A bundle module, jobs/scenarios/<bundle>.py, defines:

  BUNDLE = Bundle(name="lending", prepare=prepare)      prepare(fixture_dir, run) -> {table: [row dict of strings]}
  COMPARATORS = {"S13": Comparator(...), ...}

prepare() parses the bundle's source files (seed/fixtures/bundles/<bundle>/, in the formats the README's bundle table
names) into the rows of the bundle ontology's data_source_tables, reusing adapter parsers where one exists. The
harness resets the bundle's run (s-<bundle>), applies the bundle's constraints, loads the rows through the composed
ontology's seed mappings (graph.load.plan: same type checks, one transaction, refusal to touch another run's keys),
then runs every comparator on the four README cases.

A Comparator answers one scenario's question twice:
  graph(ctx, params)        through the bundle's canonical tools only (ctx.tool), on the loaded graph
  baseline(tables, params)  the incumbent method the README's Compare line names, over the same source rows, in Python
Both return JSON-like values with a stable order. seed/answers/scenarios/<id>.json holds, per case, the params, the
verified truth and the answers both methods must give; the run fails on any difference. The comparison counts, per
method, the cases whose answer equals the truth (or the comparator's own compare()).

Usage: python -m jobs.scenarios run [--bundle lending] [--scenario S13]     (make scenario BUNDLE=… / SCENARIO=…)
       python -m jobs.scenarios check                                      (no services)
"""

from __future__ import annotations

import csv
import hashlib
import importlib
import io
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from graph.connection import assert_run_id

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "seed/fixtures/bundles"
EVIDENCE = ROOT / "evidence/scenarios"


@dataclass
class Bundle:
    name: str
    prepare: Callable[[Path, str], dict[str, list[dict]]] | None = None  # None: core (demo42, loaded by make seed)

    @property
    def run(self) -> str:
        from jobs.scenarios.catalog import run_of
        return run_of(self.name)

    @property
    def fixtures(self) -> Path:
        return FIXTURES / self.name


@dataclass
class Comparator:
    scenario: str
    graph: Callable[[Any, dict], Any]
    baseline: Callable[[dict[str, list[dict]], dict], Any]
    method: dict = field(default_factory=dict)  # {"graph": "...", "baseline": "..."}: one line each, for the report
    compare: Callable[[dict], dict] | None = None  # results per case -> {"graph": x, "baseline": y}
    required: list[str] = field(default_factory=list)  # adapters the loader or comparator really uses (T-IDs)
    note: str | None = None  # the catalog's statusNote: what the fixture shows, what it cannot


class GraphCtx:
    """What a comparator's graph side may use: the bundle's and the core's canonical tools, nothing else."""

    def __init__(self, session, bundle: str, run: str):
        self.session, self.bundle, self.run = session, bundle, run
        self.calls: list[str] = []

    def tool(self, tool_id: str, **params) -> list[dict]:
        self.calls.append(tool_id)
        if self.bundle == "core":
            from graph.tools import run_tool
            return run_tool(self.session, tool_id, **params)
        from graph import bundles
        return bundles.run_tool(self.session, self.bundle, tool_id, **params)


def module(bundle: str):
    return importlib.import_module(f"jobs.scenarios.{bundle}")


def all_comparators(strict: bool = True) -> dict[str, Comparator]:
    from jobs.scenarios.catalog import BUNDLES
    out: dict[str, Comparator] = {}
    for b in BUNDLES:
        try:
            mod = module(b)
        except ModuleNotFoundError as e:
            if strict or e.name != f"jobs.scenarios.{b}":
                raise
            continue
        for sid, c in mod.COMPARATORS.items():
            if sid not in BUNDLES[b] or c.scenario != sid:
                raise ValueError(f"jobs/scenarios/{b}.py registers {sid}, which is not a {b} scenario")
            out[sid] = c
    return out


def _canon(v: Any) -> Any:
    return json.loads(json.dumps(v, sort_keys=True, default=str))


def tables_digest(tables: dict[str, list[dict]]) -> dict[str, str]:
    out = {}
    for t, rows in sorted(tables.items()):
        buf = io.StringIO()
        if rows:
            w = csv.DictWriter(buf, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        out[t] = hashlib.sha256(buf.getvalue().encode()).hexdigest()
    return out


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def rows(bundle: str, table: str, records: list[dict]) -> list[dict]:
    """Rows for one bundle table in the ontology's column order, as strings (CSV semantics: "" is null). Unknown keys
    are an error, so a typo cannot silently drop a value."""
    from graph import bundles
    cols = [c["name"] for c in bundles.ontology(bundle).tables[table]["columns"]]
    out = []
    for r in records:
        extra = set(r) - set(cols)
        if extra:
            raise KeyError(f"{bundle}.{table}: unknown columns {sorted(extra)}")
        out.append({c: _cell(r.get(c)) for c in cols})
    return out


def prepare(bundle: Bundle) -> dict[str, list[dict]]:
    """The bundle's source rows (strings, as the CSV-like tables of the bundle ontology). Core: demo42's tables."""
    if bundle.prepare is None:
        from graph.load import read_run
        return read_run(bundle.run)[1]
    tables = bundle.prepare(bundle.fixtures, bundle.run)
    from graph import bundles
    onto = bundles.ontology(bundle.name)
    for t, rows in tables.items():
        declared = [c["name"] for c in onto.tables[t]["columns"]]
        for i, r in enumerate(rows):
            if list(r) != declared:
                raise ValueError(f"{bundle.name}.{t} row {i}: columns {list(r)} != ontology columns {declared}")
            if any(not isinstance(v, str) for v in r.values()):
                raise ValueError(f"{bundle.name}.{t} row {i}: values must be strings, as in a CSV source")
    return tables


def load(bundle: Bundle, tables: dict[str, list[dict]]) -> dict:
    """Reset the bundle's run, apply its constraints and load its rows through the composed seed mappings."""
    from graph import bundles
    from graph.connection import SCENARIO_DATABASE, driver
    from graph.load import LoadError, _map_literal, plan
    from graph.reset import reset

    assert_run_id(bundle.run)
    if bundle.run == "demo42":
        raise ValueError("the core bundle reads demo42; it never loads or resets it")
    mig = bundles.migrate(bundle.name)  # creates the scenario database if needed
    reset(bundle.run, database=SCENARIO_DATABASE)
    onto = bundles.ontology(bundle.name)
    steps = plan(onto, bundle.run, tables)
    drv, db = driver(write=True, database=SCENARIO_DATABASE)

    def work(tx):
        for s in steps:
            if s["kind"] == "NODE" and s["rows"]:
                q = (f"UNWIND $rows AS row MATCH (n:`{s['label']}` {_map_literal('k', s['keys'])}) "
                     f"WHERE n.run <> $run RETURN n.run AS run, count(*) AS c")
                clash = tx.run(q, rows=s["rows"], run=bundle.run).data()
                if clash:
                    raise LoadError(f"{s['label']} keys already belong to other runs {clash}")
        out = []
        for s in steps:
            written = tx.run(s["cypher"], rows=s["rows"]).single()["written"] if s["rows"] else 0
            if written != len(s["rows"]):
                raise LoadError(f"{s['mapping']}: wrote {written} of {len(s['rows'])} rows (missing endpoints?)")
            out.append({"mapping": s["mapping"], "written": written, "skipped": s["skipped"]})
        return out

    with drv, drv.session(database=db) as s:
        written = s.execute_write(work)
    return {"constraints": mig, "mappings": written,
            "nodes": sum(w["written"] for w, st in zip(written, steps) if st["kind"] == "NODE"),
            "relationships": sum(w["written"] for w, st in zip(written, steps) if st["kind"] == "RELATIONSHIP")}


def run_scenario(ctx: GraphCtx, tables: dict, sid: str, comp: Comparator) -> dict:
    from jobs.scenarios.catalog import CASES, answer_key, key_problems

    key = answer_key(sid)
    if key is None:
        raise FileNotFoundError(f"no answer key seed/answers/scenarios/{sid}.json")
    problems = key_problems(sid, key)
    cases, failures = {}, list(problems)
    for name in CASES:
        c = key["cases"][name]
        params = dict(c["params"])
        ctx.calls = []
        t0 = time.perf_counter()
        g = _canon(comp.graph(ctx, params))
        g_ms = round((time.perf_counter() - t0) * 1000, 1)
        t0 = time.perf_counter()
        b = _canon(comp.baseline(tables, params))
        b_ms = round((time.perf_counter() - t0) * 1000, 1)
        if g != _canon(c["graph"]):
            failures.append(f"{name}: graph answered {g!r}, the key says {c['graph']!r}")
        if b != _canon(c["baseline"]):
            failures.append(f"{name}: baseline answered {b!r}, the key says {c['baseline']!r}")
        cases[name] = {"params": params, "graph": g, "baseline": b, "truth": c["truth"],
                       "graphMatchesTruth": g == _canon(c["truth"]), "baselineMatchesTruth": b == _canon(c["truth"]),
                       "graphMs": g_ms, "baselineMs": b_ms, "tools": sorted(set(ctx.calls))}
        if not ctx.calls:
            failures.append(f"{name}: the graph side called no canonical tool")
    if comp.compare:
        comparison = _canon(comp.compare(cases))
    else:
        comparison = {"graph": sum(c["graphMatchesTruth"] for c in cases.values()),
                      "baseline": sum(c["baselineMatchesTruth"] for c in cases.values())}
    want = {k: key["comparison"][k] for k in ("graph", "baseline")}
    if comparison != _canon(want):
        failures.append(f"comparison {comparison} != key {want}")
    return {"scenario": sid, "question": key.get("question"), "metric": key["comparison"]["metric"],
            "method": comp.method, "cases": cases, "comparison": comparison, "failures": failures,
            "ok": not failures}


def run_bundle(name: str, only: str | None = None, say=print) -> list[dict]:
    from graph.connection import SCENARIO_DATABASE, driver
    from jobs.scenarios.catalog import BUNDLES

    mod = module(name)
    bundle: Bundle = mod.BUNDLE
    t0 = time.perf_counter()
    tables = prepare(bundle)
    loaded = load(bundle, tables) if bundle.prepare is not None else None
    if loaded:
        say(f"{name}: run {bundle.run}: {loaded['nodes']} nodes, {loaded['relationships']} relationships loaded "
            f"({loaded['constraints']['created']} constraints created) in {time.perf_counter() - t0:.1f}s")
    out = []
    # The core bundle reads demo42 in the reference run's database; every other bundle lives in the scenario database.
    drv, db = driver(database=None if bundle.prepare is None else SCENARIO_DATABASE)
    with drv, drv.session(database=db) as s:
        ctx = GraphCtx(s, name, bundle.run)
        for sid in BUNDLES[name]:
            if only and sid != only:
                continue
            comp = mod.COMPARATORS.get(sid)
            if comp is None:
                continue
            r = run_scenario(ctx, tables, sid, comp)
            r.update({"bundle": name, "run": bundle.run, "tables": tables_digest(tables), "load": loaded})
            out.append(r)
            EVIDENCE.mkdir(parents=True, exist_ok=True)
            (EVIDENCE / f"{sid}.json").write_text(json.dumps(r, indent=2, default=str) + "\n")
            say(f"  {sid} {'ok  ' if r['ok'] else 'FAIL'} {r['metric']}: graph {r['comparison']['graph']}, "
                f"baseline {r['comparison']['baseline']}" + ("" if r["ok"] else "\n      " +
                                                              "\n      ".join(r["failures"])))
    return out
