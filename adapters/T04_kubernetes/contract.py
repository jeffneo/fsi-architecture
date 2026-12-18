"""T04 Kubernetes: pods, PVCs, zones and services of a Neo4j Helm deployment (README T04).

Source: the Kubernetes API's own JSON, as `kubectl get nodes -l topology.kubernetes.io/zone -o json` and
`kubectl get pvc,pods,svc -n <namespace> -o json` return it, merged into one v1 List. Neo4j's Helm chart deploys each
server as its own release; the pods carry helm.neo4j.com/neo4j.name (the cluster), helm.neo4j.com/instance (the
member) and, when the chart's clustering is configured, helm.neo4j.com/clustering=true.
Normalized: one record per pod: pod, namespace, workload, member, node, zone, phase, ready, claim and its phase and
storage class, the services selecting it, image digest, clustered.
Effect (operations bundle): Cluster (the platform), Host per node with IN_ZONE and MEMBER_OF, Zone, Workload per Neo4j
deployment with SCHEDULED_ON its cluster and each member's node, Image with RUNS_IMAGE.
Outcome: per workload, members by zone and whether losing any one zone leaves a majority of members available (README
design question: "what did the last zone drill miss?"), members lost (pending) and whether their volumes are still bound for
restore, deployments replicated without the clustering configuration (README: "pod replication alone does not
configure clustering"), and unbound claims.

Live (service): k3s v1.35.12 in a privileged container. The check sends the happy fixture's objects through the API
server: nodes, persistent volumes for the claims (static binding), claims, services and pods are created, node and pod
status are written through the status subresource (there is no kubelet behind the fixture's nodes), and the same
`kubectl get` commands read them back; the adapter on that output must equal expected/happy.json.
"""

from __future__ import annotations

import json
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t04"
TENANT = "N"
SOURCE = "kubernetes"
CLUSTER = {"id": "T04-CL1", "name": "graph-platform"}   # the cluster the collector is pointed at (activation)
ZONE_LABEL = "topology.kubernetes.io/zone"
WL, MEMBER, CLUSTERING = "helm.neo4j.com/neo4j.name", "helm.neo4j.com/instance", "helm.neo4j.com/clustering"


def _ready(p: dict) -> bool:
    return any(c["type"] == "Ready" and c["status"] == "True" for c in p.get("status", {}).get("conditions", []))


def exchange(raw: bytes, case: str) -> Exchange:
    items = json.loads(raw)["items"]
    nodes = {i["metadata"]["name"]: i for i in items if i["kind"] == "Node"}
    pvcs = {(i["metadata"]["namespace"], i["metadata"]["name"]): i for i in items if i["kind"] == "PersistentVolumeClaim"}
    svcs = [i for i in items if i["kind"] == "Service"]
    pods = sorted((i for i in items if i["kind"] == "Pod"), key=lambda p: (p["metadata"]["namespace"],
                                                                         p["metadata"]["name"]))
    normalized = []
    for p in pods:
        md, spec, st = p["metadata"], p["spec"], p.get("status", {})
        labels = md.get("labels", {})
        claim = next((v["persistentVolumeClaim"]["claimName"] for v in spec.get("volumes", [])
                      if "persistentVolumeClaim" in v), None)
        c = pvcs.get((md["namespace"], claim)) if claim else None
        nd = spec.get("nodeName")
        digest = next((cs.get("imageID") for cs in st.get("containerStatuses", []) if cs.get("imageID")), None)
        normalized.append({
            "pod": md["name"], "namespace": md["namespace"], "workload": labels.get(WL), "member": labels.get(MEMBER),
            "node": nd, "zone": nodes.get(nd, {}).get("metadata", {}).get("labels", {}).get(ZONE_LABEL) if nd else None,
            "phase": st.get("phase"), "ready": _ready(p), "pvc": claim,
            "pvcPhase": c.get("status", {}).get("phase") if c else None,
            "storageClass": c["spec"].get("storageClassName") if c else None,
            "services": sorted(s["metadata"]["name"] for s in svcs if s["metadata"]["namespace"] == md["namespace"]
                               and s["spec"].get("selector") and all(labels.get(k) == v for k, v in
                                                                      s["spec"]["selector"].items())),
            "image": spec["containers"][0]["image"], "imageDigest": digest,
            "clustered": labels.get(CLUSTERING) == "true"})
    workloads, not_clustered, pending = [], [], []
    for wl in sorted({r["workload"] for r in normalized if r["workload"]}):
        ms = [r for r in normalized if r["workload"] == wl]
        avail = [r for r in ms if r["phase"] == "Running" and r["ready"]]
        zones: dict[str, list[str]] = {}
        for r in ms:
            if r["zone"]:
                zones.setdefault(r["zone"], []).append(r["member"])
        clustered = all(r["clustered"] for r in ms)
        breaks = [z for z in sorted(zones) if sum(1 for r in avail if r["zone"] != z) * 2 <= len(ms)]
        workloads.append({"workload": wl, "members": len(ms), "available": len(avail), "clustered": clustered,
                          "zones": {z: sorted(m) for z, m in sorted(zones.items())},
                          "survivesZoneLoss": clustered and not breaks, "zoneLossBreaksQuorum": breaks})
        if len(ms) > 1 and not clustered:
            not_clustered.append(wl)
        pending += [{"pod": r["pod"], "pvc": r["pvc"], "pvcPhase": r["pvcPhase"],
                     "restorable": r["pvcPhase"] == "Bound"} for r in ms if r["phase"] != "Running"]
    unbound = sorted(f"{ns}/{n}" for (ns, n), c in pvcs.items() if c.get("status", {}).get("phase") != "Bound")
    stamps = [c["lastTransitionTime"] for p in pods for c in p.get("status", {}).get("conditions", [])
              if c.get("lastTransitionTime")] + [p["status"]["startTime"] for p in pods
                                                 if p.get("status", {}).get("startTime")]
    at = max(stamps)
    eff = _effect(normalized, nodes, at)
    outcome = {"pods": len(normalized), "workloads": workloads, "replicatedNotClustered": not_clustered,
               "pendingMembers": pending, "unboundClaims": unbound}
    return Exchange(normalized=normalized, effect=eff, outcome=outcome)


def _effect(normalized: list[dict], nodes: dict, at: str) -> Effect:
    eff = Effect()
    env = {"source": SOURCE, "version": 1, "observedAt": at, "effectiveFrom": at, "run": RUN}
    cl = {"tenant": TENANT, "id": CLUSTER["id"]}
    used = sorted({r["node"] for r in normalized if r["node"]})
    kubelet = next((nodes[n]["status"]["nodeInfo"]["kubeletVersion"] for n in used), None)
    eff.nodes.append(node("Cluster", cl, name=CLUSTER["name"], platform="kubernetes", platformVersion=kubelet,
                          sourceId=CLUSTER["id"], **env))

    def k(label_id):
        return {"tenant": TENANT, "id": label_id}

    def r(type_, a, b, sid):
        eff.rels.append(rel(type_, a, b, {"tenant": TENANT, "source": SOURCE, "sourceId": sid, "version": 1},
                            observedAt=at, effectiveFrom=at, run=RUN))
    zones = set()
    for n in used:
        md, info = nodes[n]["metadata"], nodes[n]["status"]["nodeInfo"]
        z = md["labels"].get(ZONE_LABEL)
        eff.nodes.append(node("Host", k(f"T04-{n}"), hostname=n, os=info.get("osImage"),
                              kernel=info.get("kernelVersion"), sourceId=n, **env))
        r("MEMBER_OF", ("Host", k(f"T04-{n}")), ("Cluster", cl), f"{n}@{CLUSTER['id']}")
        if z:
            zones.add((z, md["labels"].get("topology.kubernetes.io/region", z[:-1])))
            r("IN_ZONE", ("Host", k(f"T04-{n}")), ("Zone", k(f"T04-{z}")), f"{n}@{z}")
    for z, region in sorted(zones):
        eff.nodes.append(node("Zone", k(f"T04-{z}"), name=z, region=region, sourceId=z, **env))
    images = set()
    for wl in sorted({(x["namespace"], x["workload"]) for x in normalized if x["workload"]}):
        ms = [x for x in normalized if (x["namespace"], x["workload"]) == wl]
        wid = f"T04-{wl[0]}-{wl[1]}"
        eff.nodes.append(node("Workload", k(wid), name=wl[1], namespace=wl[0], replicas=len(ms),
                              sourceId=f"{wl[0]}/{wl[1]}", **env))
        r("SCHEDULED_ON", ("Workload", k(wid)), ("Cluster", cl), f"{wid}@{CLUSTER['id']}")
        for x in ms:
            if x["node"]:
                r("SCHEDULED_ON", ("Workload", k(wid)), ("Host", k(f"T04-{x['node']}")), f"{x['pod']}@{x['node']}")
        for dg in sorted({x["imageDigest"] for x in ms if x["imageDigest"]}):
            iid = f"T04-{dg.rsplit(':', 1)[-1][:16]}"
            if iid not in images:
                images.add(iid)
                ref = next(x["image"] for x in ms if x["imageDigest"] == dg)
                eff.nodes.append(node("Image", k(iid), name=ref.rsplit(":", 1)[0], tag=ref.rsplit(":", 1)[-1],
                                      digest=dg, sourceId=dg, **env))
            r("RUNS_IMAGE", ("Workload", k(wid)), ("Image", k(iid)), f"{wid}->{iid}")
    eff.nodes.sort(key=lambda n: (n["label"], n["key"]["id"]))
    eff.rels.sort(key=lambda x: (x["type"], x["key"]["sourceId"]))
    return eff


# ---------------- live: k3s ----------------
def _apply_shape(i: dict) -> dict:
    md = i["metadata"]
    keep = {k: md[k] for k in ("name", "namespace", "labels", "annotations") if k in md}
    if "annotations" in keep:  # drop what the server and its controllers wrote (binding, last-applied)
        keep["annotations"] = {k: v for k, v in keep["annotations"].items() if not k.startswith(
            ("pv.kubernetes.io/", "volume.kubernetes.io/", "volume.beta.kubernetes.io/", "kubectl.kubernetes.io/"))}
    spec = dict(i.get("spec", {}))
    if i["kind"] == "Service":
        for f in ("clusterIP", "clusterIPs", "ipFamilies", "ipFamilyPolicy", "internalTrafficPolicy"):
            spec.pop(f, None)
    return {"apiVersion": i["apiVersion"], "kind": i["kind"], "metadata": keep, "spec": spec}


def send(env, service: str, fixture: dict) -> str:
    """Create the fixture's objects in the cluster, write their status, and read them back as kubectl returns them."""
    def kubectl(*args, stdin=None):
        return env.exec(service, "kubectl", *args, stdin=stdin, timeout=120)
    items = fixture["items"]
    ns = sorted({i["metadata"]["namespace"] for i in items if "namespace" in i["metadata"]})
    for n in ns:
        kubectl("create", "namespace", n)
        env.wait_for(lambda n=n: kubectl("get", "serviceaccount", "default", "-n", n, "-o", "name"), 60)
    pvs = []
    for c in (i for i in items if i["kind"] == "PersistentVolumeClaim" and i["spec"].get("volumeName")):
        pvs.append({"apiVersion": "v1", "kind": "PersistentVolume", "metadata": {"name": c["spec"]["volumeName"]},
                    "spec": {"capacity": {"storage": c["spec"]["resources"]["requests"]["storage"]},
                             "accessModes": c["spec"]["accessModes"], "storageClassName": c["spec"]["storageClassName"],
                             "persistentVolumeReclaimPolicy": "Retain",
                             "hostPath": {"path": f"/var/lib/t04/{c['spec']['volumeName']}"},
                             "claimRef": {"namespace": c["metadata"]["namespace"], "name": c["metadata"]["name"]}}})
    order = ("Node", "PersistentVolumeClaim", "Service", "Pod")
    objs = [_apply_shape(i) for k in order for i in items if i["kind"] == k]
    kubectl("create", "-f", "-", stdin=json.dumps({"apiVersion": "v1", "kind": "List", "items": pvs + objs}))
    for i in items:
        if i["kind"] in ("Node", "Pod") and i.get("status"):
            target = ["node", i["metadata"]["name"]] if i["kind"] == "Node" else \
                ["pod", i["metadata"]["name"], "-n", i["metadata"]["namespace"]]
            kubectl("patch", *target, "--subresource=status", "--type=merge", "-p",
                    json.dumps({"status": i["status"]}))
    bound = [i for i in items if i["kind"] == "PersistentVolumeClaim" and i["spec"].get("volumeName")]
    for c in bound:
        env.wait_for(lambda c=c: kubectl("get", "pvc", c["metadata"]["name"], "-n", c["metadata"]["namespace"], "-o",
                                         "jsonpath={.status.phase}") == "Bound", 60)
    got = json.loads(kubectl("get", "nodes", "-l", ZONE_LABEL, "-o", "json"))["items"]
    for n in ns:
        got += json.loads(kubectl("get", "pvc,pods,svc", "-n", n, "-o", "json"))["items"]
    return json.dumps({"apiVersion": "v1", "kind": "List", "items": got}, indent=1)


def live_check(env) -> LiveResult:
    env.wait_for(lambda: "Ready" in env.exec("k3s", "kubectl", "get", "nodes", "--no-headers"), 120)
    out = send(env, "k3s", json.loads((HERE / "fixtures/happy.k8s.json").read_text()))
    server = json.loads(env.exec("k3s", "kubectl", "version", "-o", "json"))["serverVersion"]["gitVersion"]
    return LiveResult(version=server, exchange=exchange(out.encode(), "happy"),
                      detail={"objectsReadBack": len(json.loads(out)["items"]),
                              "note": "nodes have no kubelet; their status and the pods' status are written via the "
                                      "status subresource from the fixture"})


CONTRACT = Contract(
    id="T04",
    source_format="Kubernetes API JSON (kubectl get nodes / pvc,pods,svc -o json, merged into a v1 List) of a Neo4j "
                  "Helm deployment",
    ontology="operations",
    cases=[Case("happy", "fixtures/happy.k8s.json",
                "Three Neo4j Helm servers of the clustered deployment 'graph' run on nodes in three zones with bound "
                "zonal volumes behind one Bolt service: losing any one zone leaves two of three members, a majority."),
           Case("edge", "fixtures/edge.k8s.json",
                "README acceptance (member loss and restore; pod replication alone does not configure clustering): "
                "server-1 and server-2 share eu-west-1a, so that zone's loss breaks quorum (what a drill that only "
                "killed pods would miss); server-3 is lost (Pending) but its claim is still bound, so it can be "
                "restored; 'reports' runs two replicas without the clustering configuration, and one of its claims "
                "is unbound. Actually killing a member and restoring it needs a real multi-node cluster.")],
    exchange=exchange,
    live=Live(kind="service", version="v1.35.12+k3s1", check=live_check, compose="live/compose.yml",
              compare="exact",
              note="rancher/k3s:v1.35.12-k3s1, privileged, single server; fixture objects created and read back"),
    activation="Point kubectl (read-only RBAC on nodes, and pods, PVCs and services in the Neo4j namespace) at the "
               "cluster, run the two `kubectl get ... -o json` commands on a schedule and after each drill, and set "
               "CLUSTER to the cluster's inventory id.",
    upstream="Kubernetes v1.35 API (k3s v1.35.12+k3s1); Neo4j Helm chart labels",
    license="Apache-2.0",
)
