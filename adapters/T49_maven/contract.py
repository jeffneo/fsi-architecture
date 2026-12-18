"""T49 Apache Maven: CycloneDX SBOM (and POM XML) → dependency inventory with depth and driver support (README T49).

Source: the CycloneDX JSON BOM the cyclonedx-maven-plugin writes for a build (components, nested shaded components and
the dependency graph), plus POM XML (parse_pom) for what a repository's head declares.
Normalized: one record per component: group, name, version, purl (without qualifiers), scope, depth from the root
(null when the dependency graph does not reach it), direct, linkage (dynamic: a jar on the class path; bundled: shaded
inside another jar).
Effect (operations bundle): a SoftwarePackage node per shipped component (scope other than excluded).
Acceptance (README: "Verify transitive dependencies and supported driver versions"): depth comes from the BOM's own
dependency graph, not from the component list; components the graph never reaches and graph references with no
component are reported, never guessed; every Neo4j Java driver found anywhere in the tree (shaded copies included) is
checked against the supported lines (6.x, and 5.x from 5.28 LTS).

Live: Maven 3.8.4 (local) resolves live/pom.xml from Maven Central and the pinned cyclonedx-maven-plugin 2.9.3 writes
the BOM (reproducible: outputTimestamp fixed); the adapter must produce expected/happy.json from it.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node

HERE = Path(__file__).parent
RUN = "x-t49"
TENANT = "N"
OBSERVED = "2026-06-01T08:00:00Z"  # the build's outputTimestamp: a reproducible BOM carries no time of its own
DRIVER = ("org.neo4j.driver", "neo4j-java-driver")
PLUGIN = "2.9.3"


def purl(p: str) -> str:
    return p.split("?", 1)[0]


def driver_supported(version: str) -> bool:
    """Neo4j 2026.x: Java driver 6.x, or the 5.28 LTS line."""
    m = re.match(r"(\d+)\.(\d+)", version)
    if not m:
        return False
    major, minor = int(m.group(1)), int(m.group(2))
    return major >= 6 or (major == 5 and minor >= 28)


def parse_bom(raw: bytes) -> tuple[list[dict], dict]:
    bom = json.loads(raw)
    root = bom["metadata"]["component"]
    comps: dict[str, dict] = {}

    def walk(items, parent=None):
        for c in items or []:
            comps[c["bom-ref"]] = {**c, "_parent": parent}
            walk(c.get("components"), c["bom-ref"])

    walk(bom.get("components"))
    graph = {d["ref"]: list(d.get("dependsOn", [])) for d in bom.get("dependencies", [])}
    depth = {root["bom-ref"]: 0}
    frontier = [root["bom-ref"]]
    while frontier:  # breadth-first: the shortest path from the root is the depth
        nxt = []
        for ref in frontier:
            for dep in graph.get(ref, []):
                if dep not in depth:
                    depth[dep] = depth[ref] + 1
                    nxt.append(dep)
        frontier = nxt
    dangling = sorted(purl(r) for r in depth if r != root["bom-ref"] and r not in comps)
    records = []
    for ref, c in comps.items():
        d = depth.get(ref)
        parent = c["_parent"]
        scope = c.get("scope") or (comps[parent].get("scope") if parent else None) or "required"
        records.append({"group": c.get("group", ""), "name": c["name"], "version": c.get("version", ""),
                        "purl": purl(c.get("purl") or ref), "scope": scope, "depth": d, "direct": d == 1,
                        "linkage": "bundled" if parent else "dynamic"})
    records.sort(key=lambda r: (r["purl"], r["linkage"]))
    meta = {"root": {"group": root.get("group", ""), "name": root["name"], "version": root.get("version", ""),
                     "publisher": root.get("publisher")},
            "dangling": dangling, "timestamp": bom["metadata"].get("timestamp")}
    return records, meta


def parse_vex(raw: bytes) -> list[dict]:
    """CycloneDX VEX: vulnerabilities[].analysis.state per affected ref → affected / not_affected /
    under_investigation (exploitable → affected; in_triage → under_investigation; resolved → not_affected)."""
    states = {"exploitable": "affected", "not_affected": "not_affected", "false_positive": "not_affected",
              "resolved": "not_affected", "resolved_with_pedigree": "not_affected", "in_triage": "under_investigation"}
    out = []
    for v in json.loads(raw).get("vulnerabilities", []):
        a = v.get("analysis", {})
        for target in v.get("affects", []):
            out.append({"vulnerability": v["id"], "ref": target["ref"],
                        "status": states.get(a.get("state"), "under_investigation"),
                        "justification": a.get("justification")})
    return sorted(out, key=lambda r: (r["vulnerability"], r["ref"]))


_NS = {"m": "http://maven.apache.org/POM/4.0.0"}


def parse_pom(raw: bytes) -> dict:
    """POM XML → coordinates, organization, properties and declared dependencies (${property} versions resolved from
    the POM's own properties; nothing is resolved transitively: that is what a repository search sees)."""
    root = ET.fromstring(raw)

    def t(el, path):
        x = el.find(path, _NS)
        return x.text.strip() if x is not None and x.text else None

    props = {p.tag.split("}", 1)[1]: (p.text or "").strip() for p in root.find("m:properties", _NS) or []}
    sub = lambda s: re.sub(r"\$\{([^}]+)\}", lambda m: props.get(m.group(1), m.group(0)), s) if s else s
    deps = [{"groupId": t(d, "m:groupId"), "artifactId": t(d, "m:artifactId"), "version": sub(t(d, "m:version")),
             "scope": t(d, "m:scope") or "compile"}
            for d in root.findall("m:dependencies/m:dependency", _NS)]
    return {"groupId": t(root, "m:groupId"), "artifactId": t(root, "m:artifactId"), "version": t(root, "m:version"),
            "organization": t(root, "m:organization/m:name"), "properties": props,
            "dependencies": sorted(deps, key=lambda d: (d["groupId"], d["artifactId"]))}


def exchange(raw: bytes, case: str) -> Exchange:
    records, meta = parse_bom(raw)
    at = meta["timestamp"] or OBSERVED
    eff = Effect()
    for r in records:
        if r["scope"] == "excluded":
            continue
        if any(n["key"]["id"] == f"T49:{r['purl']}" for n in eff.nodes):
            continue  # the same coordinate twice (a shaded copy of a jar also on the class path): one package node
        eff.nodes.append(node("SoftwarePackage", {"tenant": TENANT, "id": f"T49:{r['purl']}"},
                              name=f"{r['group']}:{r['name']}", packageVersion=r["version"], ecosystem="maven",
                              purl=r["purl"], source="cyclonedx-maven", sourceId=r["purl"], version=1,
                              observedAt=at, effectiveFrom=at, run=RUN))
    drivers = sorted(({"version": r["version"], "depth": r["depth"], "linkage": r["linkage"],
                       "supported": driver_supported(r["version"])}
                      for r in records if (r["group"], r["name"]) == DRIVER), key=lambda d: d["version"])
    outcome = {"root": meta["root"],
               "components": len(records),
               "direct": sorted(r["purl"] for r in records if r["direct"]),
               "transitive": sum(1 for r in records if r["depth"] is not None and r["depth"] > 1),
               "unreachable": sorted(r["purl"] for r in records if r["depth"] is None),
               "dangling": meta["dangling"],
               "excluded": sorted(r["purl"] for r in records if r["scope"] == "excluded"),
               "drivers": drivers,
               "unsupportedDrivers": [d["version"] for d in drivers if not d["supported"]],
               "driverConflict": len({d["version"] for d in drivers}) > 1}
    return Exchange(normalized=records, effect=eff, outcome=outcome)


def live_check(env) -> LiveResult:
    out = HERE / "live/out/bom.json"
    if out.exists():
        out.unlink()
    version_text = env.run("mvn", "-v")
    version = re.search(r"Apache Maven (\S+)", version_text).group(1)
    env.run("mvn", "-q", "-B", "-f", str(HERE / "live/pom.xml"),
            f"org.cyclonedx:cyclonedx-maven-plugin:{PLUGIN}:makeBom", timeout=600)
    raw = out.read_bytes()
    return LiveResult(version=version, exchange=exchange(raw, "happy"),
                      detail={"plugin": f"cyclonedx-maven-plugin {PLUGIN}", "bomBytes": len(raw),
                              "java": next((ln.strip() for ln in version_text.splitlines()
                                            if ln.startswith("Java version")), None)})


CONTRACT = Contract(
    id="T49",
    source_format="CycloneDX 1.6 JSON BOM (cyclonedx-maven-plugin) and Maven POM 4.0.0 XML",
    ontology="operations",
    cases=[Case("happy", "fixtures/happy.cdx.json",
                "A real BOM from the pinned plugin for a synthetic service that pins neo4j-java-driver 6.5.0: 16 "
                "components, one direct, the rest transitive at depths 2–4 from the BOM's dependency graph; the "
                "driver line is supported."),
           Case("edge", "fixtures/edge.cdx.json",
                "README acceptance: transitive dependencies are verified against the dependency graph (an orphan "
                "component and a dangling reference are reported), and a shaded copy of driver 4.4.12 bundled inside "
                "an internal library is found and flagged unsupported beside the direct 5.28.5. Whether the shaded "
                "driver is actually loaded at run time needs a runtime inventory.")],
    exchange=exchange,
    live=Live(kind="tool", version="3.8.4", check=live_check,
              note="local Apache Maven 3.8.4 on Java 21 with org.cyclonedx:cyclonedx-maven-plugin:2.9.3; resolves "
                   "from Maven Central"),
    activation="Add the pinned cyclonedx-maven-plugin to the application build (makeAggregateBom in the package "
               "phase), publish target/bom.json with the build record, and run the adapter on it. parse_pom reads "
               "repository heads for comparison.",
    upstream="Apache Maven 3.8.4; cyclonedx-maven-plugin 2.9.3; CycloneDX 1.6",
    license="Apache-2.0",
)
