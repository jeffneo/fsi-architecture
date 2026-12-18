"""Recorded run: a verified offline replay of the guided walkthrough, labelled with its recording date and build.
Puts the run into each control state in turn, stores every console view's gateway response, every architecture's
baseline and the integration health, then resets the run to the known snapshot.

The console shows a recording only when the operator chooses it, never as a silent substitute, and labels every
screen with the recording date and the build (commit, and whether the tree had uncommitted changes).

Usage: python -m services.presenter.record --run demo42    (make record; make rehearse runs it after its checks)
Output: evidence/recordings/<UTC time>-<commit>/recording.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from graph.connection import assert_run_id
from services.devtoken import mint
from services.presenter import controls, integrations, scenes

ROOT = Path(__file__).resolve().parents[2]
RECORDINGS = ROOT / "evidence/recordings"


def build() -> dict:
    def git(*a):
        return subprocess.run(["git", *a], check=False, cwd=ROOT, capture_output=True, text=True).stdout.strip()

    from graph.ontology import Ontology

    return {"commit": git("rev-parse", "HEAD")[:12] or "unknown", "dirty": bool(git("status", "--porcelain")),
            "ontologyVersion": Ontology.load().doc["version"]}


def gateway(base: str, view: dict, tenant: str = "N") -> tuple[int, dict]:
    body = json.dumps(view["body"]).encode() if view["body"] is not None else None
    req = urllib.request.Request(base + view["path"], data=body, method=view["method"],
                                 headers={"Authorization": f"Bearer {mint(view['persona'], tenant)}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, json.loads(raw) if raw else {}


def baseline(scene: str, run: str, as_of: str | None = None) -> dict:
    """The architecture's incumbent answer (services/demo.py). B and C follow the as-of clock; the others answer the
    architecture's fixed question."""
    from graph.connection import driver
    from services import demo

    if scene == "F":
        return demo.scene_f(run)
    drv, db = driver()
    with drv, drv.session(database=db) as s:
        if scene == "E":
            return demo.scene_e(s, drv, db)
        if scene == "G":
            return demo.scene_g(s, run)
        if scene in ("B", "C") and as_of:
            return {"B": demo.scene_b, "C": demo.scene_c}[scene](s, as_of)
        return {"A": demo.scene_a, "B": demo.scene_b, "C": demo.scene_c, "D": demo.scene_d}[scene](s)


def baseline_keys(scene: dict) -> list[tuple[str, str | None]]:
    """Recording keys for an architecture's baselines: `B@<asOf>` per as-of stop for B and C, else the architecture ID.
    console/src/api.ts baselineKey builds the same keys."""
    if scene["id"] in ("B", "C"):
        return [(f"{scene['id']}@{v['asOf']}", v["asOf"]) for v in scene["views"] if v["asOf"]]
    return [(scene["id"], None)]


def record(run: str, base: str, say=print) -> Path:
    assert_run_id(run)
    cat = scenes.catalog(run)
    out = {"recordedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "build": build(), "run": run,
           "gateway": base, "catalog": cat, "states": {}}
    for state in cat["states"]:
        t0 = time.perf_counter()
        controls.enter(run, state)
        responses = {}
        for s in cat["scenes"]:
            for v in s["views"]:
                code, body = gateway(base, v)
                responses[scenes.request_key(state, v["persona"], v["method"], v["path"], v["body"])] = {
                    "status": code, "body": body}
        base_by_scene = {}
        for s in cat["scenes"]:
            for key, as_of in baseline_keys(s):
                try:
                    base_by_scene[key] = baseline(s["id"], run, as_of)
                except Exception as e:  # noqa: BLE001 - recorded as unavailable, like the console shows it live
                    base_by_scene[key] = {"unavailable": f"{type(e).__name__}: {e}"}
        out["states"][state] = {"status": controls.status(run), "responses": responses, "baselines": base_by_scene}
        say(f"recorded run: {state}: {len(responses)} responses, {len(base_by_scene)} baselines in "
            f"{time.perf_counter() - t0:.1f}s")
    out["integrations"] = integrations.health()
    controls.reset(run)
    b = out["build"]
    dest = RECORDINGS / f"{out['recordedAt'].replace(':', '').replace('-', '')}-{b['commit'][:7]}"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "recording.json").write_text(json.dumps(out, default=str) + "\n")
    say(f"recorded run: wrote {dest.relative_to(ROOT)}/recording.json (build {b['commit'][:7]}"
        f"{', uncommitted changes' if b['dirty'] else ''}); run {run} reset to the known snapshot")
    return dest


def available() -> list[dict]:
    """Recordings on disk, newest first, with their labels (no bodies)."""
    out = []
    for f in sorted(RECORDINGS.glob("*/recording.json"), reverse=True):
        with f.open() as fh:
            head = json.loads(fh.read())
        out.append({"id": f.parent.name, "recordedAt": head["recordedAt"], "build": head["build"],
                    "run": head["run"], "states": list(head["states"])})
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--gateway", default=None, help="default: CF_GATEWAY_URL or http://127.0.0.1:8090")
    a = ap.parse_args(argv)
    from services.presenter.server import gateway_url

    record(a.run, a.gateway or gateway_url())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
