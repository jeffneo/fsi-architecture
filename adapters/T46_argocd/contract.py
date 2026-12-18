"""T46 Argo CD: Application YAML revision, cluster, chart (README T46).

Source: the Application resource as `kubectl get application <name> -n argocd -o yaml` (or `argocd app get -o yaml`)
returns it: spec (repository, chart path, target revision, destination cluster, sync policy) and status (sync and
health, managed resources, deployment history, last operation).
Normalized: one record per deployment in the history: application, history id, revision, chart path, repository,
destination cluster and namespace, deploy start and finish, who initiated it.
Effect (operations bundle): Cluster (the destination) and the Application's Workload, SCHEDULED_ON. Revisions have no
home in the bundle (proposed: a Release node, or Workload.revision with effective dates); they are in the normalized
records.
Outcome: the README design question "who can prove which release was running?": the release intervals (revision, from,
to, initiated by) from the history, the revision running now and whether Git has moved past it; and the acceptance
check: automated pruning without a confirmation gate, claims that the next sync would prune, and rollbacks (which
restore manifests, not data: recovery has to be tested separately).

Live: none here (see live_blocker).
"""

from __future__ import annotations

from pathlib import Path

import yaml

from adapters.contract import Case, Contract, Effect, Exchange, node, rel

HERE = Path(__file__).parent
RUN = "x-t46"
TENANT = "N"
SOURCE = "argocd"
VOLUME_KINDS = {"PersistentVolumeClaim", "PersistentVolume"}


def _who(init: dict | None) -> str:
    init = init or {}
    return "automated" if init.get("automated") else init.get("username", "unknown")


def exchange(raw: bytes, case: str) -> Exchange:
    app = yaml.safe_load(raw.decode())
    spec, st = app["spec"], app.get("status", {})
    dest = spec["destination"]
    cluster = dest.get("name") or dest.get("server")
    hist = sorted(st.get("history", []), key=lambda h: h["id"])
    normalized = [{"application": app["metadata"]["name"], "id": h["id"], "revision": h["revision"],
                   "chart": h.get("source", {}).get("path") or h.get("source", {}).get("chart"),
                   "repoURL": h.get("source", {}).get("repoURL"), "cluster": cluster, "namespace": dest["namespace"],
                   "deployStartedAt": h.get("deployStartedAt"), "deployedAt": h["deployedAt"],
                   "initiatedBy": _who(h.get("initiatedBy"))} for h in hist]
    releases = [{"revision": h["revision"], "from": h["deployedAt"],
                 "to": hist[i + 1]["deployedAt"] if i + 1 < len(hist) else None, "initiatedBy": h["initiatedBy"]}
                for i, h in enumerate(normalized)]
    rollbacks = [{"id": h["id"], "toRevision": h["revision"], "by": h["initiatedBy"],
                  "note": "rollback restores manifests only; test data recovery separately"}
                 for i, h in enumerate(normalized) if any(p["revision"] == h["revision"] for p in normalized[:i])
                 and normalized[i - 1]["revision"] != h["revision"]]
    running = normalized[-1]["revision"] if normalized else None
    sync = st.get("sync", {})
    policy = spec.get("syncPolicy") or {}
    auto_prune = bool((policy.get("automated") or {}).get("prune"))
    gated = any(o in ("Prune=confirm", "Prune=false") for o in policy.get("syncOptions") or [])
    pending = sorted(f"{r.get('namespace')}/{r['name']}" for r in st.get("resources", [])
                     if r["kind"] in VOLUME_KINDS and r.get("requiresPruning"))
    problems = []
    if auto_prune and not gated:
        problems.append("automated prune without Prune=confirm: a values change can delete data volumes unreviewed")
    if pending:
        problems.append(f"the next sync would prune {', '.join(pending)}")
    if sync.get("revision") and running and sync["revision"] != running:
        problems.append(f"Git is at {sync['revision'][:12]} but {running[:12]} is deployed ({sync.get('status')})")
    outcome = {"application": app["metadata"]["name"], "cluster": cluster, "releases": releases,
               "runningRevision": running, "gitRevision": sync.get("revision"), "syncStatus": sync.get("status"),
               "health": (st.get("health") or {}).get("status"), "automatedPrune": auto_prune,
               "volumeChangesGated": gated or not auto_prune, "pendingVolumePrunes": pending,
               "rollbacks": rollbacks, "problems": problems}
    at = normalized[-1]["deployedAt"] if normalized else st.get("reconciledAt")
    env = {"source": SOURCE, "version": 1, "observedAt": st.get("reconciledAt", at), "effectiveFrom": at, "run": RUN}
    cl = {"tenant": TENANT, "id": f"T46-{cluster}"}
    wl = {"tenant": TENANT, "id": f"T46-{dest['namespace']}-{app['metadata']['name']}"}
    eff = Effect(
        nodes=[node("Cluster", cl, name=cluster, platform="kubernetes", sourceId=cluster, **env),
               node("Workload", wl, name=app["metadata"]["name"], namespace=dest["namespace"],
                    sourceId=f"{app['metadata']['namespace']}/{app['metadata']['name']}", **env)],
        rels=[rel("SCHEDULED_ON", ("Workload", wl), ("Cluster", cl),
                  {"tenant": TENANT, "source": SOURCE, "sourceId": f"{wl['id']}@{cluster}", "version": 1},
                  observedAt=env["observedAt"], effectiveFrom=at, run=RUN)])
    return Exchange(normalized=normalized, effect=eff, outcome=outcome)


CONTRACT = Contract(
    id="T46",
    source_format="Argo CD Application resource YAML (argoproj.io/v1alpha1) with status: sync, health, resources, "
                  "history, operationState",
    ontology="operations",
    cases=[Case("happy", "fixtures/happy.application.yaml",
                "graph-prod reconciled from Git: two automated deployments give the release intervals (revision "
                "9a8b… from 1 December, 4f1c… from 10 December, still running and in sync); pruning is not automated "
                "and Prune=confirm gates it."),
           Case("edge", "fixtures/edge.application.yaml",
                "README acceptance (gate destructive volume changes; test recovery separately from manifest "
                "rollback): automated prune with no gate while the data claim requires pruning, a manual rollback "
                "to 9a8b… by the release manager (manifests only), and Git already at a newer revision than the one "
                "deployed. Testing data recovery itself needs a cluster with the volume.")],
    exchange=exchange,
    live=None,
    live_blocker="Not run. Argo CD needs a Kubernetes cluster (k3s v1.35.12 runs here, see T04) plus its controller, "
                 "repo-server and redis (install manifests from the argoproj/argo-cd release), and a Git repository "
                 "the repo-server can clone: network use here is limited to image and package pulls, so the check "
                 "would need an in-cluster Git server holding a chart, which was not built in this phase. The "
                 "adapter reads only the Application resource, so a live check would apply a synced Application and "
                 "read it back as T04 does.",
    activation="Read Applications with `kubectl get applications -n argocd -o yaml` (read-only RBAC on "
               "applications.argoproj.io) or `argocd app get <name> -o yaml` after every sync and on a schedule; "
               "history keeps the last revisionHistoryLimit deployments (default 10), so collect more often than "
               "that rolls over.",
    upstream="Argo CD 3.x Application CRD (argoproj.io/v1alpha1)",
    license="Apache-2.0",
)
