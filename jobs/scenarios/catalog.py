"""Scenario catalog: one record per README scenario (S01–S40), like the adapter manifest is for T-IDs.

  python -m jobs.scenarios.catalog init       create contracts/scenarios.yaml from the README (refuses to overwrite)
  python -m jobs.scenarios.catalog sync       refresh README-owned fields, keep the maintained ones
  python -m jobs.scenarios.catalog built      mark scenarios with a comparator and an answer key "fixture only" and copy
                                              each comparator's required adapters and note into the catalog
  python -m jobs.scenarios.catalog check      README and catalog agree; schema-valid; every scenario has a bundle, an
                                              owner, a fixture, a comparator and an answer key with all four cases

The README owns id, sector, title, owner (the stakeholder role that asks the question), question, dataPath, approach,
compare and stack. The catalog owns bundle, adapter roles, status and notes. Comparators live in jobs/scenarios/<bundle>.py and
answer keys in seed/answers/scenarios/<id>.json.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import jsonschema
import yaml

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "README.md"
CATALOG = ROOT / "contracts/scenarios.yaml"
SCHEMA = ROOT / "contracts/schemas/scenarios.schema.json"
ANSWERS = ROOT / "seed/answers/scenarios"
CASES = ("positive", "near_miss", "out_of_time", "restricted")
FIELDS = {"Data path": "dataPath", "Approach": "approach", "Compare": "compare", "Stack": "stack"}
# Scenario → fixture bundle. The README's seven bundles plus two: "core" reuses the tiny A–G dataset ("unless the A–G
# walkthrough already supplies them"); "payments" covers the payments and retail banking scenarios no README bundle
# names.
BUNDLES = {
    "core": ["S01", "S02", "S04", "S05"],
    "payments": ["S10", "S11", "S12", "S15", "S33"],
    "lending": ["S13", "S14", "S22"],
    "insurance": ["S03", "S23", "S24", "S36"],
    "supervision": ["S08", "S27", "S37", "S39"],
    "trading": ["S16", "S17", "S18", "S19", "S20"],
    "funds": ["S07", "S25", "S26", "S34", "S38"],
    "research": ["S06", "S09", "S21", "S35"],
    "operations": ["S28", "S29", "S30", "S31", "S32", "S40"],
}
BUNDLE_TITLES = {"core": "Core walkthrough (tiny A–G dataset)", "payments": "Payments and retail banking",
                 "lending": "Lending and private credit", "insurance": "Insurance", "supervision": "Supervision",
                 "trading": "Trading and exchanges", "funds": "Funds and ratings",
                 "research": "Private equity and research", "operations": "Operations and resilience"}
STATUSES = ["unbuilt", "fixture only", "blocked"]


def bundle_of(sid: str) -> str:
    return next(b for b, ids in BUNDLES.items() if sid in ids)


def run_of(bundle: str) -> str:
    return "demo42" if bundle == "core" else f"s-{bundle}"


def parse_readme(text: str | None = None) -> list[dict]:
    text = text or README.read_text()
    part = text[text.index("## Scenario catalog"):text.index("## Release gates and handoff")]
    out = []
    for block in re.split(r"\n(?=### S\d{2} )", part)[1:]:
        m = re.match(r"### (S\d{2}) · (.+?) — (.+)$", block.splitlines()[0])
        q = re.search(r"^\*\*(.+?)\*\* — (.+)$", block, re.MULTILINE)
        e = {"id": m.group(1), "sector": m.group(2).strip(), "title": m.group(3).strip(),
             "owner": q.group(1).strip(), "question": q.group(2).strip()}
        for label, key in FIELDS.items():
            fm = re.search(rf"- \*\*{label}\*\* — (.+)", block)
            e[key] = fm.group(1).strip() if fm else None
        e["stack"] = re.findall(r"\b(T\d{2})\b", e["stack"] or "")
        out.append(e)
    return out


def new_record(e: dict) -> dict:
    b = bundle_of(e["id"])
    return {**e, "bundle": b, "run": run_of(b), "requiredAdapters": [], "optionalAdapters": list(e["stack"]),
            "fieldOwner": None, "status": "unbuilt", "statusNote": None}


def load() -> dict:
    return yaml.safe_load(CATALOG.read_text())


def write(cat: dict) -> None:
    header = ("# Scenario catalog: one record per README scenario. README-owned fields are refreshed by\n"
              "# `python -m jobs.scenarios.catalog sync`; bundle, adapter roles, status and notes are edited here.\n"
              "# owner is the stakeholder role the README names; fieldOwner is the assigned owner (README M8), not\n"
              "# yet assigned. Status: unbuilt, fixture only (comparator passes on the bundle fixture in Neo4j), blocked.\n")
    CATALOG.write_text(header + yaml.safe_dump(cat, sort_keys=False, width=120, allow_unicode=True))


def sync() -> int:
    cat = load()
    recs = {r["id"]: r for r in cat["scenarios"]}
    out = []
    for e in parse_readme():
        r = recs.get(e["id"]) or new_record(e)
        r.update(e)
        out.append(r)
    cat["scenarios"] = out
    write(cat)
    return len(out)


def mark_built() -> list[str]:
    from jobs.scenarios import harness
    cat = load()
    comps = harness.all_comparators(strict=False)
    done = []
    for r in cat["scenarios"]:
        c = comps.get(r["id"])
        if c is None or answer_key(r["id"]) is None:
            continue
        r["status"] = "fixture only"
        r["requiredAdapters"] = sorted(c.required)
        r["optionalAdapters"] = [t for t in r["stack"] if t not in c.required]
        r["statusNote"] = c.note
        done.append(r["id"])
    write(cat)
    return done


def answer_key(sid: str) -> dict | None:
    p = ANSWERS / f"{sid}.json"
    return json.loads(p.read_text()) if p.is_file() else None


def check(require_built: bool = False) -> list[str]:
    from jobs.scenarios import harness

    problems = []
    cat = load()
    for err in jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text())).iter_errors(cat):
        problems.append(f"schema: {'/'.join(map(str, err.absolute_path))}: {err.message[:160]}")
    readme = {e["id"]: e for e in parse_readme()}
    recs = {r["id"]: r for r in cat.get("scenarios", [])}
    if sorted(readme) != sorted(recs):
        problems.append(f"README and catalog IDs differ: {sorted(set(readme) ^ set(recs))}")
    adapter_ids = {r["id"] for r in yaml.safe_load((ROOT / "adapters/manifest.yaml").read_text())["adapters"]}
    comparators = harness.all_comparators(strict=False)
    for sid, r in recs.items():
        for k in ("sector", "title", "owner", "question", "dataPath", "approach", "compare", "stack"):
            if sid in readme and r.get(k) != readme[sid][k]:
                problems.append(f"{sid}.{k} differs from the README; run `catalog sync`")
        if r["bundle"] != bundle_of(sid) or r["run"] != run_of(r["bundle"]):
            problems.append(f"{sid}: bundle/run must be {bundle_of(sid)}/{run_of(bundle_of(sid))}")
        for t in r["requiredAdapters"] + r["optionalAdapters"]:
            if t not in adapter_ids:
                problems.append(f"{sid}: unknown adapter {t}")
        if set(r["requiredAdapters"]) & set(r["optionalAdapters"]):
            problems.append(f"{sid}: an adapter is both required and optional")
        if sid in comparators and r["status"] == "fixture only" and \
                sorted(r["requiredAdapters"]) != sorted(comparators[sid].required):
            problems.append(f"{sid}: requiredAdapters differ from the comparator's; run `catalog built`")
        if set(r["stack"]) - set(r["requiredAdapters"]) - set(r["optionalAdapters"]):
            problems.append(f"{sid}: stack adapters must be listed as required or optional")
        built = r["status"] == "fixture only"
        if built or require_built:
            if sid not in comparators:
                problems.append(f"{sid}: no comparator registered in jobs/scenarios/{r['bundle']}.py")
            key = answer_key(sid)
            if key is None:
                problems.append(f"{sid}: no answer key seed/answers/scenarios/{sid}.json")
            else:
                problems += [f"{sid}: {p}" for p in key_problems(sid, key)]
            if r["bundle"] != "core" and not (ROOT / "seed/fixtures/bundles" / r["bundle"]).is_dir():
                problems.append(f"{sid}: no fixture directory seed/fixtures/bundles/{r['bundle']}")
    return problems


def key_problems(sid: str, key: dict) -> list[str]:
    p = []
    if key.get("scenario") != sid:
        p.append("answer key names another scenario")
    if sorted(key.get("cases", {})) != sorted(CASES):
        p.append(f"answer key cases must be exactly {list(CASES)}")
    for name, c in key.get("cases", {}).items():
        for k in ("params", "truth", "graph", "baseline", "why"):
            if k not in c:
                p.append(f"case {name} lacks {k}")
    if "comparison" not in key or not {"metric", "graph", "baseline"} <= set(key["comparison"]):
        p.append("answer key lacks comparison {metric, graph, baseline}")
    return p


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "check"
    if cmd == "init":
        if CATALOG.exists():
            print("catalog exists; use `sync`", file=sys.stderr)
            return 1
        write({"catalogVersion": 1, "bundles": BUNDLE_TITLES, "scenarios": [new_record(e) for e in parse_readme()]})
        print(f"catalog: created {CATALOG.relative_to(ROOT)}")
        return 0
    if cmd == "sync":
        print(f"catalog: synced {sync()} scenarios")
        return 0
    if cmd == "built":
        done = mark_built()
        print(f"catalog: {len(done)} scenarios fixture only: {' '.join(done)}")
        return 0
    problems = check(require_built="--all" in argv)
    for x in problems:
        print("  -", x)
    counts: dict[str, int] = {}
    for r in load()["scenarios"]:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(f"scenarios: {'INVALID' if problems else 'OK'} {sum(counts.values())} scenarios; status {counts}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
