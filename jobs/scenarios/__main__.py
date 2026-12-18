"""python -m jobs.scenarios run [--bundle B] [--scenario S] | check   (see jobs/scenarios/harness.py)"""

from __future__ import annotations

import argparse
import sys

from jobs.scenarios import catalog, harness


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m jobs.scenarios")
    ap.add_argument("command", choices=["run", "check"])
    ap.add_argument("--bundle")
    ap.add_argument("--scenario")
    a = ap.parse_args(argv)
    if a.command == "check":
        return catalog.main(["check"])
    if a.scenario:
        bundles = [catalog.bundle_of(a.scenario)]
    elif a.bundle:
        bundles = [a.bundle]
    else:
        bundles = [b for b in catalog.BUNDLES if harness.all_comparators(strict=False).keys() & set(catalog.BUNDLES[b])]
    results = []
    for b in bundles:
        results += harness.run_bundle(b, a.scenario)
    bad = [r["scenario"] for r in results if not r["ok"]]
    print(f"scenarios: {len(results) - len(bad)} of {len(results)} passed" + (f"; failed {', '.join(bad)}" if bad else ""))
    return 1 if bad or not results else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
