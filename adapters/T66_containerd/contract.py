"""T66 containerd: runtime JSON digest, pod, node, time (README T66).

Source: one node's runtime as the CRI reports it (`crictl pods -o json`, `crictl ps -a -o json`,
`crictl images -o json` against containerd), with the node name and collection time from the inventory collector,
and the images the deployment manifests declare for each workload (from Git).
Normalized: one record per container: node, namespace, pod, workload, container, state, the image the pod asked for,
its repo digest, every tag containerd holds for that image (aliases), and the creation time.
Effect (operations bundle): Host (the node), an Image per digest, a Workload per declared or running workload,
RUNS_IMAGE and SCHEDULED_ON.
Outcome: the README design question "which running workloads differ from deployment manifests?" (a declared tag that none
of the running image's tags matches), declared workloads not running, and the acceptance check: short-lived
containers (exited) are reconciled, not dropped, and image aliases (several tags, one digest) resolve to one image.

Live (service): k3s v1.35.12's embedded containerd runs live/happy.yaml's pods (busybox pulled by containerd);
crictl reads the runtime and the adapter runs on that. Pod ids and times differ per run, so the comparison is on the
outcome.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t66"
TENANT = "N"
SOURCE = "cri"
APP = "app.kubernetes.io/name"


def _ns_time(ns: str) -> str:
    return datetime.fromtimestamp(int(ns) / 1e9, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _short(ref: str) -> str:
    return ref.removeprefix("docker.io/library/").removeprefix("docker.io/")


def exchange(raw: bytes, case: str) -> Exchange:
    doc = json.loads(raw)
    images = {i["id"]: i for i in doc["images"]["images"]}
    sandboxes = {p["id"]: p for p in doc["pods"]["items"]}
    normalized = []
    for c in doc["containers"]["containers"]:
        sb = sandboxes.get(c["podSandboxId"], {})
        img = images.get(c["imageRef"], {})
        normalized.append({
            "node": doc["node"], "namespace": c["labels"]["io.kubernetes.pod.namespace"],
            "pod": c["labels"]["io.kubernetes.pod.name"], "workload": sb.get("labels", {}).get(APP),
            "container": c["metadata"]["name"], "state": c["state"].removeprefix("CONTAINER_").lower(),
            "requested": c["image"].get("userSpecifiedImage") or None,
            "digest": (img.get("repoDigests") or [c["imageRef"]])[0],
            "tags": sorted(img.get("repoTags") or []), "createdAt": _ns_time(c["createdAt"])})
    normalized.sort(key=lambda r: (r["namespace"], r["pod"], r["container"]))
    running = {}
    for r in normalized:
        running.setdefault((r["namespace"], r["workload"]), []).append(r)
    drift, missing = [], []
    for d in sorted(doc.get("declared", []), key=lambda d: (d["namespace"], d["workload"])):
        rs = running.get((d["namespace"], d["workload"]))
        if not rs:
            missing.append(f"{d['namespace']}/{d['workload']}")
            continue
        off = sorted({r["digest"] for r in rs if d["image"] not in r["tags"]})
        if off:
            drift.append({"workload": f"{d['namespace']}/{d['workload']}", "declared": _short(d["image"]),
                          "running": [_short(x) for x in off],
                          "runningTags": sorted({_short(t) for r in rs for t in r["tags"]})})
    used = {r["digest"]: r["tags"] for r in normalized}
    outcome = {
        "node": doc["node"], "containers": len(normalized),
        "running": sum(r["state"] == "running" for r in normalized),
        "exited": sorted(f"{r['namespace']}/{r['pod']}" for r in normalized if r["state"] == "exited"),
        "images": [{"digest": _short(dg), "tags": [_short(t) for t in tags]} for dg, tags in sorted(used.items())],
        "aliases": sorted(_short(dg) for dg, tags in used.items() if len(tags) > 1),
        "driftFromManifests": drift, "declaredNotRunning": missing}
    return Exchange(normalized=normalized, effect=_effect(doc, normalized), outcome=outcome)


def _effect(doc: dict, normalized: list[dict]) -> Effect:
    at = doc["collectedAt"]
    env = {"source": SOURCE, "version": 1, "observedAt": at, "effectiveFrom": at, "run": RUN}
    eff = Effect()
    host = {"tenant": TENANT, "id": f"T66-{doc['node']}"}
    eff.nodes.append(node("Host", host, hostname=doc["node"], sourceId=doc["node"], **env))
    seen_img, seen_wl, seen_rel = set(), set(), set()
    for r in normalized:
        iid = f"T66-{r['digest'].rsplit(':', 1)[-1][:16]}"
        if iid not in seen_img:
            seen_img.add(iid)
            first = r["tags"][0] if r["tags"] else r["digest"]
            eff.nodes.append(node("Image", {"tenant": TENANT, "id": iid}, name=first.rsplit(":", 1)[0],
                                  tag=first.rsplit(":", 1)[-1] if r["tags"] else None, digest=r["digest"],
                                  sourceId=r["digest"], **env))
        wid = f"T66-{r['namespace']}-{r['workload'] or r['pod']}"
        if wid not in seen_wl:
            seen_wl.add(wid)
            n = sum(1 for x in normalized if (x["namespace"], x["workload"] or x["pod"]) ==
                    (r["namespace"], r["workload"] or r["pod"]) and x["state"] == "running")
            eff.nodes.append(node("Workload", {"tenant": TENANT, "id": wid}, name=r["workload"] or r["pod"],
                                  namespace=r["namespace"], replicas=n, sourceId=wid, **env))
        for type_, to, sid in (("RUNS_IMAGE", ("Image", {"tenant": TENANT, "id": iid}), f"{wid}->{iid}"),
                               ("SCHEDULED_ON", ("Host", host), f"{wid}@{doc['node']}")):
            if sid not in seen_rel:
                seen_rel.add(sid)
                eff.rels.append(rel(type_, ("Workload", {"tenant": TENANT, "id": wid}), to,
                                    {"tenant": TENANT, "source": SOURCE, "sourceId": sid, "version": 1},
                                    observedAt=at, effectiveFrom=at, run=RUN))
    eff.nodes.sort(key=lambda n: (n["label"], n["key"]["id"]))
    eff.rels.sort(key=lambda x: (x["type"], x["key"]["sourceId"]))
    return eff


def live_check(env) -> LiveResult:
    fixture = json.loads((HERE / "fixtures/happy.cri.json").read_text())
    env.wait_for(lambda: "Ready" in env.exec("k3s", "kubectl", "get", "nodes", "--no-headers"), 120)
    env.exec("k3s", "kubectl", "create", "namespace", "payments")
    env.wait_for(lambda: env.exec("k3s", "kubectl", "get", "sa", "default", "-n", "payments", "-o", "name"), 60)
    env.exec("k3s", "kubectl", "apply", "-f", "-", stdin=(HERE / "live/happy.yaml").read_text())
    want = sum(1 for _ in fixture["containers"]["containers"])
    env.wait_for(lambda: env.exec("k3s", "kubectl", "get", "pods", "-n", "payments", "--no-headers")
                 .count("Running") == want, 180, every=3)
    doc = {"node": fixture["node"], "collectedAt": fixture["collectedAt"], "declared": fixture["declared"],
           "pods": json.loads(env.exec("k3s", "crictl", "pods", "-o", "json")),
           "containers": json.loads(env.exec("k3s", "crictl", "ps", "-a", "-o", "json")),
           "images": json.loads(env.exec("k3s", "crictl", "images", "-o", "json"))}
    version = next(line.split()[-1] for line in env.exec("k3s", "crictl", "version").splitlines()
                   if line.startswith("RuntimeVersion"))
    return LiveResult(version=version, exchange=exchange(json.dumps(doc).encode(), "happy"),
                      detail={"runtime": "containerd (k3s embedded)", "pods": len(doc["pods"]["items"])})


CONTRACT = Contract(
    id="T66",
    source_format="CRI JSON from crictl (pods, ps -a, images -o json) against containerd, plus the node name, "
                  "collection time and the workloads' declared images",
    ontology="operations",
    cases=[Case("happy", "fixtures/happy.cri.json",
                "Captured from k3s v1.35.12's containerd: two ledger pods run busybox 1.37.0 as declared; one image, "
                "one digest, no drift."),
           Case("edge", "fixtures/edge.cri.json",
                "README acceptance (short-lived workloads and image aliases), captured the same way from "
                "live/edge.yaml: reports asks for busybox:1.37, which containerd holds as an alias of the 1.37.0 "
                "digest (one image, two tags: no drift); the migrate pod has already exited and is still reconciled; "
                "ledger's manifest declares busybox:1.36.1 but runs the 1.37.0 digest (drift); settlement is "
                "declared but not running.")],
    exchange=exchange,
    live=Live(kind="service", version="v2.2.10-k3s1", check=live_check, compose="live/compose.yml",
              compare="outcome",
              note="containerd v2.2.10-k3s1 embedded in rancher/k3s:v1.35.12-k3s1; crictl reads the runtime; compared "
                   "on the outcome because pod ids and times differ per run"),
    activation="Run the collector as a DaemonSet with read-only access to the CRI socket "
               "(/run/containerd/containerd.sock): `crictl pods/ps -a/images -o json` per node on a schedule shorter "
               "than the shortest job, plus the declared images exported from the GitOps repository.",
    upstream="containerd 2.2 (CRI v1); crictl",
    license="Apache-2.0",
)
