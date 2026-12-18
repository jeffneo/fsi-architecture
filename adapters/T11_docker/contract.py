"""T11 Docker Engine / Moby: `docker inspect` of the CI replay containers → image digest, service, fixture (README T11).

Source: the CI job's record of a replay environment: the output of `docker inspect <containers>` and
`docker image inspect <images>` (Docker Engine API JSON), the collector's timestamp, and the production profile the
replay must match (image, edition, plugins) from the release manifest.
Normalized: one record per container: compose project and service, image reference, repo digest, Neo4j edition (the
image's NEO4J_EDITION), plugins (NEO4J_PLUGINS), the read-only fixture mounts, and whether a credential sits in the
container's own configuration (the value is never read into the output).
Effect (operations bundle): an Image per image (name, tag, digest) and a Workload per compose service, RUNS_IMAGE.
Outcome: does each replay container match production (image digest, edition, plugins), and which containers carry
credentials in their configuration that must be discarded after the run (README: "Discard test credentials").

Live (tool): the local Docker CLI creates a container from the happy fixture's image and settings (labels, env,
read-only fixture volume), inspects it and its image, and the adapter must give expected/happy.json; the container and
its volume are removed afterwards.
"""

from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t11"
TENANT = "N"
SOURCE = "docker"
CREDENTIAL_ENV = ("NEO4J_AUTH", "PASSWORD", "TOKEN", "SECRET")


def _env(items: list[str]) -> dict:
    return dict(e.split("=", 1) for e in items or [] if "=" in e)


def _ref(ref: str) -> tuple[str, str]:
    name, _, tag = ref.rpartition(":") if ":" in ref.rsplit("/", 1)[-1] else (ref, "", "latest")
    return name, tag


def exchange(raw: bytes, case: str) -> Exchange:
    doc = json.loads(raw)
    at, prod = doc["collectedAt"], doc["production"]
    images = {i["Id"]: i for i in doc["images"]}
    prod_digest = next((d for i in doc["images"] if prod["image"] in (i.get("RepoTags") or [])
                        for d in i.get("RepoDigests") or []), None)
    normalized, findings, eff = [], [], Effect()
    seen_images: set[str] = set()
    for c in doc["containers"]:
        labels = c["Config"].get("Labels") or {}
        env = _env(c["Config"].get("Env"))
        img = images.get(c["Image"], {})
        edition = _env(img.get("Config", {}).get("Env")).get("NEO4J_EDITION")
        digest = (img.get("RepoDigests") or [None])[0]
        plugins = sorted(json.loads(env.get("NEO4J_PLUGINS", "[]")))
        creds = sorted(k for k in env if any(m in k.upper() for m in CREDENTIAL_ENV) and not k.endswith("_PATH"))
        rec = {"project": labels.get("com.docker.compose.project"), "service": labels.get("com.docker.compose.service"),
               "image": c["Config"]["Image"], "imageDigest": digest, "edition": edition, "plugins": plugins,
               "fixtureMounts": sorted(m["Destination"] for m in c.get("Mounts", []) if not m.get("RW", True)),
               "credentialsInConfig": creds}
        normalized.append(rec)
        problems = []
        if digest != prod_digest:
            problems.append(f"image {rec['image']} is not production's {prod['image']}")
        if edition != prod["edition"]:
            problems.append(f"edition {edition} is not {prod['edition']}")
        missing = sorted(set(prod["plugins"]) - set(plugins))
        extra = sorted(set(plugins) - set(prod["plugins"]))
        if missing:
            problems.append(f"plugins missing: {', '.join(missing)}")
        if extra:
            problems.append(f"plugins not in production: {', '.join(extra)}")
        findings.append({"service": rec["service"], "matchesProduction": not problems, "problems": problems,
                         "discardCredentials": creds})
        name, tag = _ref(rec["image"])
        image_id = f"T11-{digest.rsplit(':', 1)[-1][:16]}" if digest else f"T11-{c['Image'][7:23]}"
        if image_id not in seen_images:
            seen_images.add(image_id)
            eff.nodes.append(node("Image", {"tenant": TENANT, "id": image_id}, name=name, tag=tag,
                                  digest=digest or c["Image"], source=SOURCE, sourceId=digest or c["Image"],
                                  version=1, observedAt=at, effectiveFrom=img.get("Created", at)[:19] + "Z",
                                  run=RUN))
        wid = f"T11-{rec['project']}-{rec['service']}"
        eff.nodes.append(node("Workload", {"tenant": TENANT, "id": wid}, name=rec["service"],
                              namespace=rec["project"], source=SOURCE, sourceId=f"{rec['project']}/{rec['service']}",
                              version=1, observedAt=at, effectiveFrom=at, run=RUN))
        eff.rels.append(rel("RUNS_IMAGE", ("Workload", {"tenant": TENANT, "id": wid}),
                            ("Image", {"tenant": TENANT, "id": image_id}),
                            {"tenant": TENANT, "source": SOURCE, "sourceId": f"{wid}->{image_id}", "version": 1},
                            observedAt=at, effectiveFrom=at, run=RUN))
    normalized.sort(key=lambda r: (r["project"] or "", r["service"] or ""))
    findings.sort(key=lambda f: f["service"] or "")
    eff.nodes.sort(key=lambda n: (n["label"], n["key"]["id"]))
    eff.rels.sort(key=lambda r: r["key"]["sourceId"])
    outcome = {"containers": len(normalized), "production": {**prod, "digest": prod_digest},
               "matchesProduction": sum(f["matchesProduction"] for f in findings), "findings": findings,
               "credentialsToDiscard": sorted(f["service"] for f in findings if f["discardCredentials"])}
    return Exchange(normalized=normalized, effect=eff, outcome=outcome)


# ---------------- live: the local Docker CLI ----------------
def _docker(*args: str) -> str:
    r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=120, check=False)
    if r.returncode != 0:
        raise RuntimeError(f"docker {' '.join(args[:3])}: {r.stderr.strip()[-400:]}")
    return r.stdout


def live_check(env) -> LiveResult:
    env.run("docker", "version", "--format", "{{.Server.Version}}")
    fixture = json.loads((HERE / "fixtures/happy.inspect.json").read_text())
    c0 = fixture["containers"][0]
    labels = {k: v for k, v in c0["Config"]["Labels"].items() if k.startswith("com.docker.compose.")}
    wanted_env = {k: v for k, v in _env(c0["Config"]["Env"]).items() if k.startswith("NEO4J_") and k not in
                  _env(fixture["images"][0]["Config"]["Env"])}
    suffix = uuid.uuid4().hex[:8]
    name, vol = f"cf-live-t11-{suffix}", f"cf-live-t11-{suffix}-fixtures"
    args = ["create", "--name", name, "--mount", f"type=volume,src={vol},dst=/import,readonly"]
    for k, v in sorted(labels.items()):
        args += ["--label", f"{k}={v}"]
    for k, v in sorted(wanted_env.items()):
        args += ["-e", f"{k}={v}"]
    try:
        _docker(*args, c0["Config"]["Image"])
        doc = {"collectedAt": fixture["collectedAt"], "production": fixture["production"],
               "containers": json.loads(_docker("inspect", name)),
               "images": json.loads(_docker("image", "inspect", c0["Config"]["Image"]))}
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
        subprocess.run(["docker", "volume", "rm", "-f", vol], capture_output=True, check=False)
    version = _docker("version", "--format", "{{.Server.Version}}").strip()
    return LiveResult(version=version, exchange=exchange(json.dumps(doc).encode(), "happy"),
                      detail={"container": name, "image": c0["Config"]["Image"], "created": "docker create (not started)"})


CONTRACT = Contract(
    id="T11",
    source_format="Docker Engine API JSON: docker inspect (containers) and docker image inspect, with the compose "
                  "labels, plus the production profile (image, edition, plugins) from the release manifest",
    ontology="operations",
    cases=[Case("happy", "fixtures/happy.inspect.json",
                "A CI replay container of the pinned Neo4j enterprise image with the production plugin set and its "
                "credential supplied by file (NEO4J_AUTH_PATH): it matches production; the Image and Workload are "
                "recorded with RUNS_IMAGE."),
           Case("edge", "fixtures/edge.inspect.json",
                "README acceptance (match production plugins and edition, discard test credentials): production now "
                "needs apoc and graph-data-science; the replay container lacks graph-data-science, a second one runs "
                "the previous release image and carries NEO4J_AUTH in its configuration, which is reported for "
                "discarding (its value is never output). Edition features beyond the image's edition and plugin "
                "list (licensed configuration) are not visible to docker inspect.")],
    exchange=exchange,
    live=Live(kind="tool", version="28.3.0", check=live_check, compare="exact",
              note="Local Docker Engine 28.3.0 (Docker Desktop): docker create + inspect of the happy fixture's "
                   "container; the container is never started and is removed with its volume"),
    activation="After the CI job starts the replay stack, run `docker inspect $(docker compose ps -q)` and "
               "`docker image inspect` on its images, wrap them with the release manifest's production profile and "
               "the collection time, and feed that to the adapter before tearing the stack down.",
    upstream="Docker Engine API 1.51 (Engine 28.3.0); neo4j:2026.11.0-enterprise",
    license="Apache-2.0",
)
