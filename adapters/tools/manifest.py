"""Adapter manifest: one record per README catalog ID (README "Start here" item 4).

  python -m adapters.tools.manifest init       create adapters/manifest.yaml from the README (refuses to overwrite)
  python -m adapters.tools.manifest check      README and manifest agree on IDs, names, types; manifest is schema-valid
  python -m adapters.tools.manifest inventory  write console/generated/integrations.json for the UI
  python -m adapters.tools.manifest contracts  set status, versions, licence and live info of every adapter with a
                                               contract (adapters/Txx_*/contract.py) from its evidence (docs/adr/006)

The README owns id, name, connection type, group and the descriptive fields. Everything else (owner,
versions, status, evidence) is maintained in the manifest and survives README edits.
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
MANIFEST = ROOT / "adapters/manifest.yaml"
SCHEMA = ROOT / "contracts/schemas/adapter-manifest.schema.json"
INVENTORY = ROOT / "console/generated/integrations.json"
README_FIELDS = {"Data and format": "dataAndFormat", "Implementation": "implementation", "Value to test": "valueToTest",
                 "Design question": "discovery", "Acceptance check": "acceptanceCheck"}
STATUSES = ["unbuilt", "configured", "fixture only", "live verified", "blocked", "failed"]


def parse_readme(text: str | None = None) -> list[dict]:
    text = text or README.read_text()
    catalog = text[text.index("## Integration catalog"):text.index("## Scenario catalog")]
    entries, group = [], None
    for block in re.split(r"\n(?=### |#### )", catalog):
        head = block.splitlines()[0]
        if head.startswith("### "):
            group = head[4:].strip()
            continue
        m = re.match(r"#### (T\d{2}) · (.+?) \((\w+)\)$", head)
        if not m:
            continue
        e = {"id": m.group(1), "name": m.group(2), "connectionType": m.group(3), "group": group}
        for label, key in README_FIELDS.items():
            fm = re.search(rf"- \*\*{re.escape(label)}\*\* — (.+)", block)
            e[key] = fm.group(1).strip() if fm else None
        refs = re.search(r"- \*\*Reference\*\* — (.+)", block)
        e["references"] = re.findall(r"\]\((https?://[^)]+)\)", refs.group(1)) if refs else []
        entries.append(e)
    return entries


def new_record(e: dict) -> dict:
    return {**e, "owner": None, "upstreamVersion": None, "license": None, "supportedTargets": [], "dependencies": [],
            "configKeys": [], "inputSchema": None, "outputSchema": None,
            "testCommand": f"make verify-adapter ID={e['id']}", "evidenceArtifact": f"evidence/adapters/{e['id']}/",
            "lastVerifiedCommit": None, "status": "unbuilt", "statusNote": None}


def load_manifest() -> dict:
    return yaml.safe_load(MANIFEST.read_text())


def check() -> list[str]:
    problems = []
    man = load_manifest()
    schema = json.loads(SCHEMA.read_text())
    for err in jsonschema.Draft202012Validator(schema).iter_errors(man):
        problems.append(f"schema: {'/'.join(map(str, err.absolute_path))}: {err.message[:160]}")
    readme = {e["id"]: e for e in parse_readme()}
    recs = {r["id"]: r for r in man.get("adapters", [])}
    if len(recs) != len(man.get("adapters", [])):
        problems.append("duplicate IDs in manifest")
    for missing in sorted(set(readme) - set(recs)):
        problems.append(f"{missing} is in the README but not the manifest")
    for extra in sorted(set(recs) - set(readme)):
        problems.append(f"{extra} is in the manifest but not the README")
    for i, r in recs.items():
        if i in readme:
            for k in ("name", "connectionType", "group", *README_FIELDS.values(), "references"):
                if r.get(k) != readme[i][k]:
                    problems.append(f"{i}.{k} differs from the README; run `manifest sync`")
    return problems


def sync() -> int:
    """Refresh README-owned fields, add new IDs, keep manifest-owned fields."""
    man = load_manifest()
    recs = {r["id"]: r for r in man["adapters"]}
    out = []
    for e in parse_readme():
        r = recs.get(e["id"]) or new_record(e)
        r.update(e)
        out.append(r)
    man["adapters"] = out
    write(man)
    return len(out)


def write(man: dict) -> None:
    header = ("# Adapter manifest: one record per README catalog ID. README-owned fields are refreshed by\n"
              "# `python -m adapters.tools.manifest sync`; owner, versions, status and evidence are edited here.\n"
              f"# Status values: {', '.join(STATUSES)}.\n")
    MANIFEST.write_text(header + yaml.safe_dump(man, sort_keys=False, width=120, allow_unicode=True))


def from_contracts() -> dict[str, str]:
    """Status rules (README M8, docs/adr/006): contract evidence passing -> fixture only; live evidence passing for the
    version the contract pins -> live verified; a failing contract -> failed. No evidence leaves the record alone."""
    from adapters.contract import harness

    man = load_manifest()
    recs = {r["id"]: r for r in man["adapters"]}
    changed: dict[str, str] = {}
    for tid in harness.all_contract_ids():
        c, d = harness.load_contract(tid)
        ev = ROOT / "evidence/adapters" / tid
        con = json.loads((ev / "contract.json").read_text()) if (ev / "contract.json").is_file() else None
        lv = json.loads((ev / "live.json").read_text()) if (ev / "live.json").is_file() else None
        if con is None:
            continue
        r = recs[tid]
        rel = d.relative_to(ROOT)
        live_ok = bool(lv and lv.get("ok") and c.live and lv.get("version") == c.live.version)
        live = {"kind": c.live.kind if c.live else None,
                "check": (f"{rel}/{c.live.compose}" if c.live and c.live.compose else
                          f"{rel}/contract.py ({c.live.kind})" if c.live else None),
                "version": c.live.version if c.live else None,
                "verifiedAt": lv["at"] if live_ok else None,
                "commit": lv["build"]["commit"] if live_ok else None,
                "dirtyTree": bool(live_ok and lv["build"]["dirty"]),
                "blocker": c.live_blocker,
                "lastFailure": (None if live_ok or not lv or lv.get("unavailable") and c.live is None
                                else "; ".join(lv.get("failures", []))[:400] or None)}
        if not con["ok"]:
            status = "failed"
            note = "Contract check failed: " + "; ".join(con["failures"])[:400]
        else:
            status = "live verified" if live_ok else "fixture only"
            cases = ", ".join(k["case"] for k in con["cases"])
            note = (f"Contract {rel}: {c.source_format}; cases {cases}"
                    + (f"; effects in ontology {c.ontology!r}" if c.ontology else "; operational outcome only")
                    + (f". Live: {c.live.kind} check against {c.live.version}" if live_ok else
                       f". Not live verified: {c.live_blocker}" if c.live_blocker else
                       ". Live check not passing yet" if c.live else "") + ".")
        new = {"status": status, "statusNote": note, "license": c.license or r.get("license"),
               "upstreamVersion": (c.live.version if live_ok else c.upstream or r.get("upstreamVersion")),
               "outputSchema": f"{rel}/{c.output_schema}", "inputSchema": f"{rel}/fixtures/",
               "testCommand": f"make verify-adapter ID={tid}", "evidenceArtifact": f"evidence/adapters/{tid}/",
               "lastVerifiedCommit": lv["build"]["commit"] if live_ok else r.get("lastVerifiedCommit"),
               "live": live}
        if any(r.get(k) != v for k, v in new.items()):
            r.update(new)
            changed[tid] = status
    write(man)
    return changed


def inventory() -> int:
    man = load_manifest()
    rows = [{k: r.get(k) for k in ("id", "name", "connectionType", "group", "status", "upstreamVersion",
                                   "lastVerifiedCommit", "evidenceArtifact", "dataAndFormat", "valueToTest",
                                   "discovery")} for r in man["adapters"]]
    INVENTORY.parent.mkdir(parents=True, exist_ok=True)
    INVENTORY.write_text(json.dumps({"generatedFrom": "adapters/manifest.yaml", "integrations": rows}, indent=2) + "\n")
    return len(rows)


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "check"
    if cmd == "init":
        if MANIFEST.exists():
            print("manifest exists; use `sync`", file=sys.stderr)
            return 1
        write({"manifestVersion": 1, "adapters": [new_record(e) for e in parse_readme()]})
        print(f"manifest: created {MANIFEST.relative_to(ROOT)}")
        return 0
    if cmd == "sync":
        print(f"manifest: synced {sync()} records")
        return 0
    if cmd == "contracts":
        changed = from_contracts()
        print(f"manifest: {len(changed)} records updated from contract evidence {changed}")
        return 0
    if cmd == "inventory":
        print(f"inventory: wrote {inventory()} integrations to {INVENTORY.relative_to(ROOT)}")
        return 0
    problems = check()
    if problems:
        print("manifest: INVALID")
        for p in problems:
            print("  -", p)
        return 1
    man = load_manifest()
    counts = {}
    for r in man["adapters"]:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(f"manifest: OK {len(man['adapters'])} adapters; status {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
