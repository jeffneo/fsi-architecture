"""T50 OKD / OpenShift: Helm values YAML storageClass, uid, route evaluated against the platform (README T50).

Source: one multi-document YAML: the Neo4j Helm chart values for a release (neo4j.name, volumes.data storage class,
securityContext, services, and the routes the platform team adds), followed by what `oc get` returns for the target
namespace (its SCC uid and supplemental-group ranges, pod-security label), the cluster's StorageClasses and its
ClusterVersion.
Normalized: one record per release: name, namespace, storage class and whether it exists and binds per zone, uid and
fsGroup, the namespace's uid range, routes, Bolt exposure, distribution and version.
Effect (operations bundle): the Cluster (platform openshift, its exact version) and the release's Workload,
SCHEDULED_ON. Outcome: the README design question "which cluster policies prevent stateful deployment?" (restricted-v2 SCC
rejecting a uid or fsGroup outside the namespace range, a missing storage class, Immediate binding for zonal data, a
Route in front of Bolt, which Routes cannot carry except as TLS passthrough), and the exact distribution whose vendor
support must be confirmed.

Live: none here (see live_blocker).
"""

from __future__ import annotations

from pathlib import Path

import yaml

from adapters.contract import Case, Contract, Effect, Exchange, node, rel

HERE = Path(__file__).parent
RUN = "x-t50"
TENANT = "N"
SOURCE = "okd"


def _range(v: str | None) -> tuple[int, int] | None:
    if not v:
        return None
    start, _, size = v.partition("/")
    return int(start), int(size)


def exchange(raw: bytes, case: str) -> Exchange:
    docs = [d for d in yaml.safe_load_all(raw.decode()) if d]
    values = next(d for d in docs if "kind" not in d)
    ns = next(d for d in docs if d.get("kind") == "Namespace")
    scs = {i["metadata"]["name"]: i for d in docs if d.get("kind") == "List" for i in d["items"]
           if i["kind"] == "StorageClass"}
    cv = next(d for d in docs if d.get("kind") == "ClusterVersion")
    ann = ns["metadata"].get("annotations", {})
    uid_range = _range(ann.get("openshift.io/sa.scc.uid-range"))
    grp_range = _range(ann.get("openshift.io/sa.scc.supplemental-groups"))
    sec = values.get("securityContext", {})
    sc_name = values.get("volumes", {}).get("data", {}).get("dynamic", {}).get("storageClassName")
    sc = scs.get(sc_name)
    routes = sorted(values.get("routes") or [], key=lambda r: r["name"])
    version = cv["status"]["desired"]["version"]
    distribution = "OKD" if "okd" in version else "OpenShift Container Platform"
    rec = {"release": values["neo4j"]["name"], "namespace": ns["metadata"]["name"], "storageClass": sc_name,
           "storageClassExists": sc is not None, "volumeBindingMode": sc.get("volumeBindingMode") if sc else None,
           "runAsUser": sec.get("runAsUser"), "fsGroup": sec.get("fsGroup"),
           "uidRange": f"{uid_range[0]}/{uid_range[1]}" if uid_range else None,
           "routes": [{"name": r["name"], "targetPort": r["targetPort"],
                       "termination": (r.get("tls") or {}).get("termination")} for r in routes],
           "boltService": values.get("services", {}).get("neo4j", {}).get("spec", {}).get("type", "ClusterIP"),
           "distribution": distribution, "version": version}

    def inside(v, rg):
        return rg is not None and v is not None and rg[0] <= v < rg[0] + rg[1]
    blockers = []
    if rec["runAsUser"] is not None and not inside(rec["runAsUser"], uid_range):
        blockers.append(f"restricted-v2 SCC: runAsUser {rec['runAsUser']} is outside the namespace uid range "
                        f"{rec['uidRange']}")
    if rec["fsGroup"] is not None and not inside(rec["fsGroup"], grp_range):
        blockers.append(f"restricted-v2 SCC: fsGroup {rec['fsGroup']} is outside the supplemental-group range")
    if not rec["storageClassExists"]:
        blockers.append(f"storage class {sc_name} does not exist (have: {', '.join(sorted(scs))})")
    elif rec["volumeBindingMode"] != "WaitForFirstConsumer":
        blockers.append(f"storage class {sc_name} binds Immediately: zonal volumes may land away from the pod")
    for r in rec["routes"]:
        if r["targetPort"] == "bolt" and r["termination"] != "passthrough":
            blockers.append(f"route {r['name']} fronts Bolt with {r['termination']} termination: Routes carry only "
                            f"HTTP or TLS passthrough; Bolt clients cannot connect")
    outcome = {"release": rec["release"], "deployable": not blockers, "blockers": blockers,
               "distribution": f"{distribution} {version}",
               "vendorSupport": f"unconfirmed: confirm Neo4j support for {distribution} {version} exactly",
               "remaining": "non-root volume permissions need a pod writing to the bound volume on the cluster"}
    at = next((h["completionTime"] for h in cv["status"].get("history", []) if h.get("version") == version
               and h.get("completionTime")), None)
    eff = None
    if at:
        env = {"source": SOURCE, "version": 1, "observedAt": at, "effectiveFrom": at, "run": RUN}
        cl, wl = {"tenant": TENANT, "id": "T50-CL1"}, {"tenant": TENANT, "id": f"T50-{rec['namespace']}-{rec['release']}"}
        eff = Effect(nodes=[
            node("Cluster", cl, name="okd-platform", platform="openshift", platformVersion=version,
                 sourceId="clusterversion/version", **env),
            node("Workload", wl, name=rec["release"], namespace=rec["namespace"], replicas=1,
                 sourceId=f"{rec['namespace']}/{rec['release']}", **env)],
            rels=[rel("SCHEDULED_ON", ("Workload", wl), ("Cluster", cl),
                      {"tenant": TENANT, "source": SOURCE, "sourceId": f"{wl['id']}@T50-CL1", "version": 1},
                      observedAt=at, effectiveFrom=at, run=RUN)])
    return Exchange(normalized=[rec], effect=eff, outcome=outcome)


CONTRACT = Contract(
    id="T50",
    source_format="Neo4j Helm chart values YAML plus `oc get` YAML for the namespace (SCC annotations), "
                  "StorageClasses and ClusterVersion, as one multi-document YAML",
    ontology="operations",
    cases=[Case("happy", "fixtures/happy.values.yaml",
                "Values adapted to OKD 4.20: uid and fsGroup inside the namespace's SCC range, the zonal "
                "WaitForFirstConsumer storage class, Bolt on a LoadBalancer service and only the browser behind an "
                "edge Route: no policy blocks the stateful deployment; vendor support for the exact OKD build "
                "remains to be confirmed."),
           Case("edge", "fixtures/edge.values.yaml",
                "README acceptance (vendor support for the exact distribution; non-root volume permissions), the part "
                "a fixture shows: the chart's default uid and fsGroup 7474 fall outside restricted-v2's range, the "
                "requested storage class does not exist, and Bolt is put behind an edge-terminated Route. Writing to "
                "the volume as the assigned non-root uid needs a running cluster.")],
    exchange=exchange,
    live=None,
    live_blocker="Needs an OKD/OpenShift cluster: an OKD 4.20 control plane (or OpenShift Local/CRC) needs at least "
                 "4 vCPUs, 10.75 GiB RAM and 35 GB disk for the VM by itself, through macOS's virtualization "
                 "framework, with a pull secret for OpenShift Local; there is no OKD container image that runs inside "
                 "Docker Desktop. MicroShift would not exercise OpenShift's SCC admission the same way. Not attempted "
                 "beyond checking those requirements.",
    activation="Render the release's values (`helm get values <release>` or the GitOps values file) and append "
               "`oc get namespace <ns> -o yaml`, `oc get storageclass -o yaml` and `oc get clusterversion version -o "
               "yaml` from a read-only service account; run the adapter before every install or upgrade.",
    upstream="OKD 4.20 (4.20.0-okd-scos.11); Neo4j Helm chart values (neo4j/neo4j)",
    license="Apache-2.0",
)
