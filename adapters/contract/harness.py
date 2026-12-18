"""Run adapter contracts (fixture) and live checks; write evidence; report coverage (README M8, docs/adr/006).

  python -m adapters.contract verify T30 [--live] [--write-expected [--force]] [--apply]
  python -m adapters.contract live [T19 T30 ...]  contract + live check for each (default: every contract with one)
  python -m adapters.contract list
  python -m adapters.contract report            fixture and live coverage, separately (make report)

verify runs every case of the contract:
  1. exchange(fixture) twice: the result must be identical (pure, deterministic)
  2. each normalized record validates against schema/normalized.schema.json
  3. the graph effect is valid in the contract's ontology (adapters/contract/effects.py)
  4. normalized, effect and outcome equal expected/<case>.json
  5. --apply (needs Neo4j): the effect MERGEs into the adapter's run twice with the counts it declares, then is deleted
--live then runs the live check (adapters/contract/live.py): the happy fixture through the real product must give
expected/happy.json again, from the pinned version.

Evidence: evidence/adapters/<id>/contract.json and live.json (source record digest, normalized result, expected
effect, actual outcome, versions, commit). Adapters built in architectures A–G keep their own tests; for those, verify runs
the manifest's testCommand.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import subprocess
import sys
import time
from pathlib import Path

import jsonschema
import yaml

from adapters.contract.model import CASE_NAMES, Contract, Exchange

ROOT = Path(__file__).resolve().parents[2]
ADAPTERS = ROOT / "adapters"
EVIDENCE = ROOT / "evidence/adapters"
MANIFEST = ROOT / "adapters/manifest.yaml"


def adapter_dir(tid: str) -> Path | None:
    found = sorted(ADAPTERS.glob(f"{tid}_*/contract.py"))
    return found[0].parent if found else None


def load_contract(tid: str) -> tuple[Contract, Path]:
    d = adapter_dir(tid)
    if d is None:
        raise FileNotFoundError(f"{tid} has no adapters/{tid}_*/contract.py")
    mod = importlib.import_module(f"adapters.{d.name}.contract")
    c: Contract = mod.CONTRACT
    if c.id != tid:
        raise ValueError(f"adapters/{d.name}/contract.py declares {c.id}, not {tid}")
    return c, d


def all_contract_ids() -> list[str]:
    return sorted(p.parent.name.split("_", 1)[0] for p in ADAPTERS.glob("T??_*/contract.py"))


def build() -> dict:
    def git(*a):
        return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()
    return {"commit": git("rev-parse", "HEAD")[:12], "dirty": bool(git("status", "--porcelain"))}


def _canon(v):
    return json.loads(json.dumps(v, sort_keys=True, default=str))


def structure_problems(c: Contract, d: Path) -> list[str]:
    p = []
    names = [k.name for k in c.cases]
    if not set(CASE_NAMES) <= set(names):
        p.append(f"cases must include {list(CASE_NAMES)}, got {names}")
    if len(set(names)) != len(names):
        p.append("duplicate case names")
    for k in c.cases:
        if not (d / k.fixture).is_file():
            p.append(f"case {k.name}: fixture {k.fixture} is missing")
        if not k.note:
            p.append(f"case {k.name}: note is empty")
    if not (d / c.output_schema).is_file():
        p.append(f"output schema {c.output_schema} is missing")
    if c.live is None and not c.live_blocker:
        p.append("no live check and no live_blocker: state why the product cannot be checked here")
    if c.live and c.live.kind == "service" and not (c.live.compose and (d / c.live.compose).is_file()):
        p.append("a service live check needs its live/compose.yml")
    if not c.activation:
        p.append("activation is empty: say how to point the adapter at a real deployment")
    return p


def run_case(c: Contract, d: Path, case, schema: dict) -> dict:
    raw = (d / case.fixture).read_bytes()
    a: Exchange = c.exchange(raw, case.name)
    b: Exchange = c.exchange(raw, case.name)
    got = _canon(a.to_json())
    fails = []
    if got != _canon(b.to_json()):
        fails.append("exchange is not deterministic: two runs on the same fixture differ")
    v = jsonschema.Draft202012Validator(schema)
    for i, rec in enumerate(got["normalized"]):
        for err in v.iter_errors(rec):
            fails.append(f"normalized[{i}]: {'/'.join(map(str, err.absolute_path)) or '<root>'}: {err.message[:160]}")
    if got["effect"] is not None:
        if c.ontology is None:
            fails.append("a graph effect needs the contract's ontology (core or a bundle)")
        else:
            from adapters.contract import effects
            fails += effects.problems(got["effect"], c.ontology, c.run)
    exp_path = d / "expected" / f"{case.name}.json"
    expected = json.loads(exp_path.read_text()) if exp_path.is_file() else None
    if expected is None:
        fails.append(f"no answer key expected/{case.name}.json")
    else:
        for part in ("normalized", "effect", "outcome"):
            if got[part] != _canon(expected.get(part)):
                fails.append(f"{part} differs from expected/{case.name}.json")
    return {"case": case.name, "note": case.note, "fixture": case.fixture,
            "source": {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
                       "excerpt": raw[:400].decode("utf-8", "replace")},
            "normalized": got["normalized"], "effect": got["effect"], "outcome": got["outcome"],
            "expected": expected, "failures": fails}


def verify(tid: str, write_expected: bool = False, force: bool = False, apply: bool = False) -> dict:
    c, d = load_contract(tid)
    t0 = time.perf_counter()
    report = {"id": tid, "kind": "contract", "adapter": d.name, "sourceFormat": c.source_format,
              "ontology": c.ontology, "run": c.run, "build": build(),
              "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "failures": structure_problems(c, d)}
    if write_expected:
        (d / "expected").mkdir(exist_ok=True)
        for k in c.cases:
            p = d / "expected" / f"{k.name}.json"
            if p.exists() and not force:
                raise FileExistsError(f"{p.relative_to(ROOT)} exists; review it, or pass --force")
            p.write_text(json.dumps(_canon(c.exchange((d / k.fixture).read_bytes(), k.name).to_json()),
                                    indent=2) + "\n")
    schema = json.loads((d / c.output_schema).read_text()) if (d / c.output_schema).is_file() else {}
    report["cases"] = [run_case(c, d, k, schema) for k in c.cases]
    if apply:
        from adapters.contract import effects
        for r in report["cases"]:
            if r["effect"] and not r["failures"]:
                r["applied"] = effects.apply(r["effect"], c.ontology, c.run)
                want = {"nodes": len(r["effect"]["nodes"]), "relationships": len(r["effect"]["rels"])}
                if r["applied"] != want:
                    r["failures"].append(f"applied twice, the graph holds {r['applied']}, expected {want}")
    report["failures"] += [f"{r['case']}: {f}" for r in report["cases"] for f in r["failures"]]
    report["ok"] = not report["failures"]
    report["seconds"] = round(time.perf_counter() - t0, 2)
    _write(tid, "contract", report)
    return report


def verify_live(tid: str) -> dict:
    from adapters.contract.live import LiveEnv, LiveUnavailable

    c, d = load_contract(tid)
    report = {"id": tid, "kind": "live", "build": build(), "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if c.live is None:
        report.update(ok=False, unavailable=True, blocker=c.live_blocker, failures=[f"blocked: {c.live_blocker}"])
        _write(tid, "live", report)
        return report
    env = LiveEnv(d)
    if c.live.kind == "service":
        env.project, env.compose_file = f"cf-live-{tid.lower()}", d / c.live.compose
    t0 = time.perf_counter()
    fails: list[str] = []
    try:
        if c.live.kind == "service":
            env.up()
        res = c.live.check(env)
        expected = json.loads((d / "expected/happy.json").read_text())
        got = _canon(res.exchange.to_json())
        parts = {"exact": ("normalized", "effect", "outcome"), "normalized": ("normalized", "effect"),
                 "outcome": ("outcome",)}[c.live.compare]
        for part in parts:
            if got[part] != _canon(expected.get(part)):
                fails.append(f"live {part} differs from expected/happy.json")
        if res.version != c.live.version:
            fails.append(f"the product reports version {res.version!r}, the contract pins {c.live.version!r}")
        report.update(version=res.version, kindOfCheck=c.live.kind, compare=c.live.compare, detail=res.detail,
                      live=got)
    except LiveUnavailable as e:
        report["unavailable"] = True
        fails.append(f"unavailable here: {e}")
    except Exception as e:  # noqa: BLE001 - a failing live check is evidence too
        fails.append(f"{type(e).__name__}: {str(e)[:1500]}")
    finally:
        if c.live.kind == "service":
            env.down()
    report.update(ok=not fails, failures=fails, seconds=round(time.perf_counter() - t0, 1))
    _write(tid, "live", report)
    return report


def _write(tid: str, kind: str, report: dict) -> None:
    out = EVIDENCE / tid
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{kind}.json").write_text(json.dumps(report, indent=2, default=str) + "\n")


def run_test_command(tid: str) -> int:
    """Adapters built for architectures A–G are verified by their own tests: the manifest's testCommand."""
    rec = next(r for r in yaml.safe_load(MANIFEST.read_text())["adapters"] if r["id"] == tid)
    cmd = rec["testCommand"]
    if cmd.startswith("make verify-adapter"):
        print(f"{tid}: no contract and no test command; status {rec['status']}"
              + (f" ({rec['statusNote']})" if rec.get("statusNote") else ""))
        return 1 if rec["status"] not in ("blocked",) else 0
    print(f"{tid}: {cmd}")
    return subprocess.run(cmd, shell=True, cwd=ROOT, check=False).returncode


def coverage() -> dict:
    man = yaml.safe_load(MANIFEST.read_text())["adapters"]
    from jobs.scenarios import catalog
    scen = catalog.load()["scenarios"]
    by_status: dict[str, list[str]] = {}
    for r in man:
        by_status.setdefault(r["status"], []).append(r["id"])
    live = [r for r in man if r["status"] == "live verified"]
    return {
        "adapters": len(man),
        "byStatus": {k: sorted(v) for k, v in sorted(by_status.items())},
        "fixtureCoverage": sum(r["status"] in ("fixture only", "live verified") for r in man),
        "liveCoverage": {"total": len(live),
                         "byKind": {k: sorted(r["id"] for r in live if (r.get("live") or {}).get("kind") == k)
                                    for k in ("service", "library", "tool")},
                         "versions": {r["id"]: (r.get("live") or {}).get("version") for r in live}},
        "liveBlocked": {r["id"]: (r.get("live") or {}).get("blocker") for r in man
                        if r["status"] != "live verified" and (r.get("live") or {}).get("blocker")},
        "blocked": {r["id"]: r["statusNote"] for r in man if r["status"] == "blocked"},
        "scenarios": {"total": len(scen),
                      "byStatus": {s: sorted(x["id"] for x in scen if x["status"] == s)
                                   for s in sorted({x["status"] for x in scen})},
                      "fieldOwnersAssigned": sum(bool(x["fieldOwner"]) for x in scen)},
        "build": build(),
    }


def main(argv: list[str]) -> int:
    if not argv or argv[0] == "list":
        for tid in all_contract_ids():
            c, d = load_contract(tid)
            live = f"live {c.live.kind} {c.live.version}" if c.live else f"live blocked: {c.live_blocker[:60]}"
            print(f"{tid} {d.name:<28} {c.ontology or 'operational':<12} {live}")
        return 0
    if argv[0] == "report":
        cov = coverage()
        out = ROOT / "evidence/coverage.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(cov, indent=2) + "\n")
        print(f"adapters: {cov['fixtureCoverage']} of {cov['adapters']} have a passing contract "
              f"({', '.join(f'{k} {len(v)}' for k, v in cov['byStatus'].items())})")
        lc = cov["liveCoverage"]
        print(f"live:     {lc['total']} live verified ({', '.join(f'{k} {len(v)}' for k, v in lc['byKind'].items())}); "
              f"{len(cov['liveBlocked'])} with a stated live blocker")
        s = cov["scenarios"]
        print(f"scenarios: {s['total']} ({', '.join(f'{k} {len(v)}' for k, v in s['byStatus'].items())}); "
              f"field owners assigned: {s['fieldOwnersAssigned']}")
        print(f"report: {out.relative_to(ROOT)}")
        return 0
    if argv[0] == "live":
        ids = argv[1:] or [t for t in all_contract_ids() if load_contract(t)[0].live]
        results = []
        for tid in ids:
            cr, lr = verify(tid), verify_live(tid)
            results.append((tid, cr["ok"] and lr["ok"]))
            print(f"{tid} contract {'ok' if cr['ok'] else 'FAIL'}, live {'ok ' + str(lr.get('version')) if lr['ok'] else 'FAIL'}"
                  + ("" if lr["ok"] else ": " + "; ".join(lr["failures"])[:300]), flush=True)
        bad = [t for t, ok in results if not ok]
        print(f"live: {len(results) - len(bad)} of {len(results)} verified" + (f"; not verified: {' '.join(bad)}" if bad else ""))
        return 1 if bad else 0
    if argv[0] != "verify" or len(argv) < 2:
        print(__doc__)
        return 2
    tid = argv[1]
    if adapter_dir(tid) is None:
        return run_test_command(tid)
    r = verify(tid, "--write-expected" in argv, "--force" in argv, "--apply" in argv)
    print(f"{tid} contract: {'ok' if r['ok'] else 'FAIL'} ({len(r['cases'])} cases, {r['seconds']}s)")
    for f in r["failures"]:
        print("  -", f)
    ok = r["ok"]
    if "--live" in argv:
        lr = verify_live(tid)
        print(f"{tid} live: {'ok' if lr['ok'] else 'FAIL'}" + (f" ({lr.get('version')})" if lr.get("version") else ""))
        for f in lr["failures"]:
            print("  -", f)
        ok = ok and lr["ok"]
    print(f"evidence: evidence/adapters/{tid}/")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
