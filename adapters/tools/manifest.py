"""Adapter manifest: one record per README catalog ID (README "Start here" item 4).

  python -m adapters.tools.manifest init       create adapters/manifest.yaml from the README (refuses to overwrite)
  python -m adapters.tools.manifest check      README and manifest agree on IDs, names, types; manifest is schema-valid
  python -m adapters.tools.manifest inventory  write console/generated/integrations.json for the UI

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
                 "Discovery": "discovery", "Acceptance check": "acceptanceCheck"}
STATUSES = ["unbuilt", "configured", "fixture only", "live verified", "blocked", "failed"]


def parse_readme(text: str | None = None) -> list[dict]:
    text = text or README.read_text()
    catalog = text[text.index("## Integration catalog"):text.index("## Scenario backlog by buyer")]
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


def inventory() -> int:
    man = load_manifest()
    rows = [{k: r[k] for k in ("id", "name", "connectionType", "group", "status", "upstreamVersion",
                               "lastVerifiedCommit", "evidenceArtifact")} for r in man["adapters"]]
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
