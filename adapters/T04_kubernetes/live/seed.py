"""Seed objects sent through k3s to capture fixtures/*.json (kubectl get -o json). Kept for regeneration; Phase 8."""
import json
import sys

DIG = "docker.io/library/neo4j@sha256:9713fd248aaecad2e8201de9f859c7f4119f5112277cadd750c5bb3337231878"
IMG = "neo4j:2026.11.0-enterprise"
T0 = "2026-12-15T08:00:00Z"
def nodeobj(name, zone):
    return {"apiVersion": "v1", "kind": "Node", "metadata": {"name": name, "labels": {
        "kubernetes.io/hostname": name, "topology.kubernetes.io/zone": zone, "topology.kubernetes.io/region": zone[:-1],
        "node.kubernetes.io/instance-type": "m7g.2xlarge"}},
        "spec": {},
        "status": {"nodeInfo": {"kubeletVersion": "v1.35.12", "osImage": "Bottlerocket OS 1.50.0 (aws-k8s-1.35)",
                   "kernelVersion": "6.12.55", "containerRuntimeVersion": "containerd://2.2.10",
                   "architecture": "arm64", "operatingSystem": "linux", "kubeProxyVersion": "", "machineID": "",
                   "systemUUID": "", "bootID": ""},
                   "conditions": [{"type": "Ready", "status": "True", "reason": "KubeletReady", "message": "kubelet is posting ready status",
                                   "lastHeartbeatTime": T0, "lastTransitionTime": T0}]}}
def pvc(name, vol, phase="Bound"):
    o = {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": {"name": name, "namespace": "graph",
         "labels": {"helm.neo4j.com/volume-role": "data"}},
         "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "100Gi"}},
                  "storageClassName": "zonal-ssd", "volumeMode": "Filesystem"}}
    if vol:
        o["spec"]["volumeName"] = vol
    return o
def pod(name, workload, member, node, claim, clustered=True, phase="Running", ready=True, start="2026-12-15T08:05:00Z", msg=None):
    labels = {"app": workload, "helm.neo4j.com/neo4j.name": workload, "helm.neo4j.com/instance": member,
              "helm.neo4j.com/pod_category": "neo4j-instance"}
    if clustered:
        labels["helm.neo4j.com/clustering"] = "true"
    spec = {"containers": [{"name": "neo4j", "image": IMG, "ports": [{"containerPort": 7687, "name": "bolt"}],
                            "volumeMounts": [{"name": "data", "mountPath": "/data"}]}],
            "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": claim}}],
            "securityContext": {"runAsNonRoot": True, "runAsUser": 7474, "fsGroup": 7474}}
    if node:
        spec["nodeName"] = node
    else:  # unschedulable: no node is in eu-west-1d
        spec["nodeSelector"] = {"topology.kubernetes.io/zone": "eu-west-1d"}
    st = {"phase": phase}
    if phase == "Running":
        st.update({"startTime": start, "conditions": [{"type": "Ready", "status": "True" if ready else "False", "lastTransitionTime": start}],
                   "containerStatuses": [{"name": "neo4j", "ready": ready, "restartCount": 0, "image": IMG, "imageID": DIG,
                                          "containerID": "containerd://" + (name.encode().hex() * 4)[:64], "started": True,
                                          "state": {"running": {"startedAt": start}}}]})
    else:
        st.update({"conditions": [{"type": "PodScheduled", "status": "False", "reason": "Unschedulable",
                                   "message": msg or "0/3 nodes are available: 3 node(s) didn't match Pod's node affinity/selector.",
                                   "lastTransitionTime": start}]})
    return {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": name, "namespace": "graph", "labels": labels},
            "spec": spec, "status": st}
def svc(name, workload, clustered=True):
    sel = {"helm.neo4j.com/neo4j.name": workload}
    if clustered:
        sel["helm.neo4j.com/clustering"] = "true"
    return {"apiVersion": "v1", "kind": "Service", "metadata": {"name": name, "namespace": "graph"},
            "spec": {"selector": sel, "ports": [{"name": "bolt", "port": 7687, "targetPort": 7687}]}}
nodes = [nodeobj("t04-node-a", "eu-west-1a"), nodeobj("t04-node-b", "eu-west-1b"), nodeobj("t04-node-c", "eu-west-1c")]
happy = nodes + [pvc(f"data-graph-server-{i}-0", f"t04-pv-{i}") for i in (1, 2, 3)] + [
    pod("graph-server-1-0", "graph", "server-1", "t04-node-a", "data-graph-server-1-0"),
    pod("graph-server-2-0", "graph", "server-2", "t04-node-b", "data-graph-server-2-0"),
    pod("graph-server-3-0", "graph", "server-3", "t04-node-c", "data-graph-server-3-0")] + [svc("graph", "graph")]
edge = nodes + [pvc(f"data-graph-server-{i}-0", f"t04-pv-{i}") for i in (1, 2, 3)] + [
    pvc("data-reports-0", "t04-pv-4"), pvc("data-reports-1", None)] + [
    pod("graph-server-1-0", "graph", "server-1", "t04-node-a", "data-graph-server-1-0"),
    pod("graph-server-2-0", "graph", "server-2", "t04-node-a", "data-graph-server-2-0"),
    pod("graph-server-3-0", "graph", "server-3", None, "data-graph-server-3-0", phase="Pending", start="2026-12-15T08:40:00Z"),
    pod("reports-0", "reports", "reports-0", "t04-node-b", "data-reports-0", clustered=False),
    pod("reports-1", "reports", "reports-1", None, "data-reports-1", clustered=False, phase="Pending", start="2026-12-15T08:30:00Z")] + [
    svc("graph", "graph"), svc("reports", "reports", clustered=False)]
which = sys.argv[1]
print(json.dumps({"apiVersion": "v1", "kind": "List", "items": happy if which == "happy" else edge}, indent=1))
