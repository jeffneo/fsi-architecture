"""T47 Istio: mesh YAML serviceAccount, destination, policy (README T47).

Source: Istio resources as YAML (security.istio.io/v1 PeerAuthentication and AuthorizationPolicy,
networking.istio.io/v1 VirtualService and DestinationRule), as written in Git or as `kubectl get -o yaml` returns
them (a v1 List is accepted).
Normalized: one record per grant an ALLOW policy makes: namespace, policy, destination workload (selector app label),
source service account (SPIFFE principal; "*" when a rule has no source), ports, methods, paths.
Effect: operational only: a grant is "may call", not an observed call, and mesh YAML carries no observation time
(a CALLS edge with evidence "declared" would fit once the collector stamps one).
Outcome: the README design question "which applications can bypass the case API?" (identities allowed straight onto the
database, and plaintext reachability where the database namespace's mTLS is not STRICT), ALLOW rules open to any
source, and the acceptance check: routes without a timeout, write routes retried on 5xx/reset, and the database's TLS
as the mesh sees it (mesh mTLS is not Neo4j's own TLS, which must be validated independently, e.g. with T10).

Live (service): istiod 1.32.2 (minimal profile, rendered by istioctl) in k3s v1.35.12. The happy policies are applied
through the API server, where Istio's validating webhook admits them, then read back with kubectl; the adapter on what
the cluster returns must equal expected/happy.json.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
DATABASE_APPS = {"neo4j"}                                    # workloads that hold the graph (activation)
FRONT_DOOR = {"cluster.local/ns/graph/sa/graph-api"}         # the only identity meant to reach them
UNSAFE_RETRY = {"5xx", "reset", "gateway-error", "retriable-status-codes"}
KINDS = {"PeerAuthentication", "AuthorizationPolicy", "VirtualService", "DestinationRule"}


def _docs(raw: bytes) -> list[dict]:
    out = []
    for d in yaml.safe_load_all(raw.decode()):
        if not d:
            continue
        out += d["items"] if d.get("kind") == "List" else [d]
    return sorted((d for d in out if d.get("kind") in KINDS),
                  key=lambda d: (d["kind"], d["metadata"]["namespace"], d["metadata"]["name"]))


def exchange(raw: bytes, case: str) -> Exchange:
    docs = _docs(raw)
    grants, mtls, routes, db_tls = [], {}, [], []
    for d in docs:
        md, spec = d["metadata"], d.get("spec") or {}
        ns = md["namespace"]
        if d["kind"] == "PeerAuthentication" and not spec.get("selector"):
            mtls[ns] = (spec.get("mtls") or {}).get("mode", "PERMISSIVE")
        elif d["kind"] == "AuthorizationPolicy" and spec.get("action", "ALLOW") == "ALLOW":
            dest = (spec.get("selector") or {}).get("matchLabels", {}).get("app", "*")
            for rule in spec.get("rules") or [{}]:
                ops = [t.get("operation", {}) for t in rule.get("to") or [{}]]
                principals = [p for f in rule.get("from") or [] for p in f.get("source", {}).get("principals", [])]
                for src in principals or ["*"]:
                    grants.append({"namespace": ns, "policy": md["name"], "destination": dest, "source": src,
                                   "ports": sorted({p for o in ops for p in o.get("ports", [])}),
                                   "methods": sorted({m for o in ops for m in o.get("methods", [])}),
                                   "paths": sorted({p for o in ops for p in o.get("paths", [])})})
        elif d["kind"] == "VirtualService":
            for r in spec.get("http") or []:
                # no retries block: Istio's default policy (2 attempts on connection-level failures) applies
                rt = r.get("retries") or {"attempts": 2, "retryOn": "connect-failure,refused-stream,unavailable"}
                retry_on = set((rt.get("retryOn") or "").split(",")) - {""}
                attempts = rt.get("attempts", 2)
                reads_only = all((m.get("method") or {}).get("exact") in ("GET", "HEAD") for m in r.get("match") or
                                 [{}])
                routes.append({"virtualService": f"{ns}/{md['name']}", "route": r.get("name"),
                               "timeout": r.get("timeout"), "retryAttempts": attempts,
                               "unsafeRetry": bool(attempts and not reads_only and retry_on & UNSAFE_RETRY)})
        elif d["kind"] == "DestinationRule" and spec["host"].split(".")[0] in DATABASE_APPS:
            mode = ((spec.get("trafficPolicy") or {}).get("tls") or {}).get("mode", "unset")
            db_tls.append({"host": spec["host"], "meshTls": mode,
                           "verdict": "plaintext to the database" if mode == "DISABLE" else
                           "mesh mTLS only: validate Neo4j's own TLS independently"})
    grants.sort(key=lambda g: (g["namespace"], g["policy"], g["destination"], g["source"]))
    db_ns = sorted({g["namespace"] for g in grants if g["destination"] in DATABASE_APPS})
    bypass = sorted({g["source"] for g in grants if g["destination"] in DATABASE_APPS and g["source"] not in FRONT_DOOR})
    bypass += [f"any workload without a mesh identity (mTLS {mtls.get(n, 'PERMISSIVE')} in {n})" for n in db_ns
               if mtls.get(n, "PERMISSIVE") != "STRICT"]
    outcome = {"grants": len(grants), "mtls": dict(sorted(mtls.items())), "bypassCaseApi": bypass,
               "openAllowRules": sorted(f"{g['namespace']}/{g['policy']} -> {g['destination']}" for g in grants
                                        if g["source"] == "*"),
               "routes": routes, "routesWithoutTimeout": [f"{r['virtualService']}#{r['route']}" for r in routes
                                                          if not r["timeout"]],
               "unsafeRetries": [f"{r['virtualService']}#{r['route']}" for r in routes if r["unsafeRetry"]],
               "databaseTls": db_tls}
    return Exchange(normalized=grants, effect=None, outcome=outcome)


# ---------------- live: istiod in k3s ----------------
def live_check(env) -> LiveResult:
    def k(*args, stdin=None):
        return env.exec("k3s", "kubectl", *args, stdin=stdin, timeout=300)
    env.wait_for(lambda: "Ready" in k("get", "nodes", "--no-headers"), 120)
    manifest = env.exec("istioctl", "istioctl", "manifest", "generate", "--set", "profile=minimal",
                        "--set", "values.pilot.resources.requests.memory=128Mi",
                        "--set", "values.pilot.resources.requests.cpu=100m", timeout=120)
    k("create", "namespace", "istio-system")
    k("apply", "--server-side", "-f", "-", stdin=manifest)
    k("-n", "istio-system", "rollout", "status", "deployment/istiod", "--timeout=300s")
    for ns in ("graph", "cases"):
        k("create", "namespace", ns)
    fixture = (HERE / "fixtures/happy.mesh.yaml").read_text()
    # the validating webhook needs istiod serving; retry until it admits the policies
    env.wait_for(lambda: k("apply", "-f", "-", stdin=fixture), 120, every=5)
    out = k("get", "peerauthentications.security.istio.io,authorizationpolicies.security.istio.io,"
               "virtualservices.networking.istio.io,destinationrules.networking.istio.io", "-A", "-o", "yaml")
    image = k("-n", "istio-system", "get", "deployment", "istiod", "-o",
              "jsonpath={.spec.template.spec.containers[0].image}")
    rejected = env.exec("k3s", "sh", "-c", "printf 'apiVersion: security.istio.io/v1\\nkind: AuthorizationPolicy\\n"
                        "metadata: {name: bad, namespace: graph}\\nspec: {action: NOPE}\\n' | kubectl apply -f - "
                        "2>&1 || true")
    version = k("-n", "istio-system", "exec", "deploy/istiod", "--", "pilot-discovery", "version", "-s").split()[-1]
    return LiveResult(version=version, exchange=exchange(out.encode(), "happy"),
                      detail={"istiod": image, "invalidPolicyAnswer": rejected.strip()[:300]})


CONTRACT = Contract(
    id="T47",
    source_format="Istio mesh YAML: PeerAuthentication, AuthorizationPolicy (security.istio.io/v1), VirtualService, "
                  "DestinationRule (networking.istio.io/v1)",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.mesh.yaml",
                "Strict mTLS in graph and cases; only case-api's identity may call graph-api and only graph-api's "
                "may open Bolt to Neo4j: nothing bypasses the case API; both routes have timeouts and only reads "
                "retry; Neo4j's traffic is mesh-mTLS, which still leaves Neo4j's own TLS to validate."),
           Case("edge", "fixtures/edge.mesh.yaml",
                "README acceptance (sidecar timeouts and routing; database TLS validated independently): the "
                "reports-batch identity may open Bolt directly and the graph namespace is PERMISSIVE, so plaintext "
                "clients bypass the case API too; a rule without a source opens graph-api to any workload; the write "
                "route has no timeout and retries on 5xx/reset; the Neo4j destination rule disables TLS. Exercising "
                "sidecar timeouts with live traffic needs workloads with sidecars.")],
    exchange=exchange,
    live=Live(kind="service", version="1.32.2", check=live_check, compose="live/compose.yml", compare="exact",
              note="istiod 1.32.2 (istioctl manifest generate, minimal profile) in rancher/k3s:v1.35.12-k3s1; "
                   "policies admitted by Istio's validating webhook and read back"),
    activation="Export the mesh resources from the GitOps repository (or `kubectl get peerauthentications,"
               "authorizationpolicies,virtualservices,destinationrules -A -o yaml`) and set DATABASE_APPS and "
               "FRONT_DOOR to the database workloads and the case API's service account.",
    upstream="Istio 1.32.2 (security.istio.io/v1, networking.istio.io/v1)",
    license="Apache-2.0",
)
