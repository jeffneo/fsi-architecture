"""End-to-end verification in one command (README M7): walk the guided walkthrough against the running systems,
check the expected figures at every step, exercise both failure modes and their recovery, reset to the known
snapshot, and write a recorded run. Fails (exit 1) on any step that does not show what the walkthrough states.

  1. preflight: the backends the local profile needs answer (Neo4j, PostgreSQL, gateway, retrieval, OpenFGA)
  2. every walkthrough step in order: put the systems into the step's state (reset first), call the step's view
     through the gateway as the step's persona, check its expectations; the same for the step's extra views
  3. every architecture's baseline runs (timed; an unavailable optional backend is reported, not failed)
  4. recovery: resuming ingestion clears stale and applies the waiting correction; reset brings the filing back
  5. reset, then write the recorded run (services/presenter/record.py) unless --no-record

Evidence: evidence/runs/<run>/rehearsal.json. Usage: python -m services.presenter.rehearse --run demo42 (make rehearse)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from graph.connection import assert_run_id
from services.presenter import controls, integrations, record, scenes

ROOT = Path(__file__).resolve().parents[2]
REQUIRED = ("neo4j", "postgres", "gateway", "retrieval", "openfga")


class Rehearsal:
    def __init__(self, run: str, gateway: str, say=print):
        assert_run_id(run)
        self.run, self.gateway, self.say = run, gateway, say
        self.cat = scenes.catalog(run)
        self.views = scenes.views(self.cat)
        self.steps: list[dict] = []

    def check(self, view_id: str, expect: list) -> dict:
        v = self.views[view_id]
        t0 = time.perf_counter()
        status, body = record.gateway(self.gateway, v)
        ms = round((time.perf_counter() - t0) * 1000)
        failures = [] if status == 200 else [f"HTTP {status}: {body.get('message') or body.get('error')}"]
        if not failures:
            for path, want in expect:
                got = scenes.pick(body, path)
                if got != want:
                    failures.append(f"{path}: expected {want!r}, got {got!r}")
        return {"view": view_id, "persona": v["persona"], "request": f"{v['method']} {v['path']}", "status": status,
                "ms": ms, "stale": body.get("stale"), "failures": failures}

    def enter(self, state: str) -> int:
        if controls.status(self.run)["state"] == state:
            return 0
        t0 = time.perf_counter()
        controls.enter(self.run, state)
        return round((time.perf_counter() - t0) * 1000)

    def step(self, s: dict) -> dict:
        setup_ms = self.enter(s["state"])
        checks = [self.check(s["view"], s["expect"])] + [self.check(a["view"], a["expect"]) for a in s.get("also", [])]
        out = {"at": s["at"], "scene": s["scene"], "state": s["state"], "action": s["action"], "setupMs": setup_ms,
               "checks": checks}
        if s.get("needs") and any(c["status"] == 404 for c in checks):
            out["skipped"] = f"needs {s['needs']}"
            for c in checks:
                c["failures"] = []
        return out

    def recovery(self) -> list[dict]:
        out = []
        self.enter("paused")
        r = controls.resume(self.run)
        c = self.check("c.0603", [["stale", False], ["groups.groupId=AT.bps", 2000], ["disputed.0.bps", 3000]])
        out.append({"action": "resume ingestion", "ms": r["ms"], "checks": [c]})
        self.enter("filing-removed")
        r = controls.reset(self.run)
        c = self.check("e.graph", [["abstained", False], ["citations.#", 2]])
        out.append({"action": "reset brings the filing back", "ms": r["ms"], "checks": [c]})
        return out

    def baselines(self) -> list[dict]:
        out = []
        for s in self.cat["scenes"]:
            for key, as_of in record.baseline_keys(s):
                t0 = time.perf_counter()
                try:
                    b = record.baseline(s["id"], self.run, as_of)
                    note = b.get("missing") or (b.get("externalMetric") if isinstance(b.get("externalMetric"), str)
                                                else None)
                    err = None
                except Exception as e:  # noqa: BLE001 - a failing baseline is a verification failure
                    note, err = None, f"{type(e).__name__}: {e}"
                out.append({"baseline": key, "ms": round((time.perf_counter() - t0) * 1000), "note": note,
                            "failures": [err] if err else []})
        return out

    def run_all(self, do_record: bool = True) -> dict:
        t0 = time.perf_counter()
        live = {p["id"]: p for p in integrations.health()["live"]}
        missing = [k for k in REQUIRED if not live[k]["up"]]
        if missing:
            raise SystemExit(f"end-to-end verification: not running: {', '.join(missing)} ({'; '.join(live[k]['detail'] for k in missing)})"
                             "; run make up")
        report = {"run": self.run, "build": record.build(), "startedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                  "backends": {k: {"up": v["up"], "detail": v["detail"]} for k, v in live.items()}}
        for s in self.cat["runbook"]:
            r = self.step(s)
            self.steps.append(r)
            self.say(line(r))
        report["steps"] = self.steps
        report["recovery"] = self.recovery()
        for r in report["recovery"]:
            self.say(f"  recovery  {r['action']:<34} {r['ms']:>6} ms  {verdict(r['checks'])}")
        report["baselines"] = self.baselines()
        for b in report["baselines"]:
            self.say(f"  baseline  {b['baseline']:<34} {b['ms']:>6} ms  "
                     f"{'FAIL ' + b['failures'][0] if b['failures'] else 'ok'}{' (' + b['note'] + ')' if b['note'] else ''}")
        controls.reset(self.run)
        failures = [f for s in self.steps + report["recovery"] for c in s["checks"] for f in c["failures"]] + \
                   [f for b in report["baselines"] for f in b["failures"]]
        report["failures"] = failures
        report["ok"] = not failures
        report["seconds"] = round(time.perf_counter() - t0, 1)
        if do_record and report["ok"]:
            report["recording"] = record.record(self.run, self.gateway, self.say).name
        out = ROOT / "evidence/runs" / self.run
        out.mkdir(parents=True, exist_ok=True)
        (out / "rehearsal.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
        return report


def verdict(checks: list[dict]) -> str:
    fails = [f for c in checks for f in c["failures"]]
    return "ok" if not fails else "FAIL " + "; ".join(fails)


def line(r: dict) -> str:
    ms = sum(c["ms"] for c in r["checks"])
    v = f"skipped ({r['skipped']})" if r.get("skipped") else verdict(r["checks"])
    return f"  {r['scene']}  {r['state']:<15} {r['action'][:40]:<40} {ms:>5} ms  {v}"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--no-record", action="store_true", help="skip writing the recorded run")
    a = ap.parse_args(argv)
    from services.presenter.server import gateway_url

    print(f"end-to-end verification: run {a.run}, gateway {gateway_url()}")
    rep = Rehearsal(a.run, gateway_url()).run_all(do_record=not a.no_record)
    print(f"end-to-end verification: {'PASSED' if rep['ok'] else 'FAILED'} in {rep['seconds']}s; run {a.run} reset to the known "
          f"snapshot; evidence/runs/{a.run}/rehearsal.json"
          + (f"; recorded run evidence/recordings/{rep['recording']}" if rep.get("recording") else ""))
    for f in rep["failures"]:
        print(f"  failure: {f}")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
