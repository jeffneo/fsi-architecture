"""Operations and resilience bundle (README fixture bundle: OTLP spans, SBOM JSON, dependency YAML, roles CSV,
release digests). Run s-operations; ontology contracts/ontology/bundles/operations.yaml.

Sources in seed/fixtures/bundles/operations/:
  architecture.yaml    the declared architecture (the CMDB view): providers, zones, hosts, applications, services
  traces.otlp.json     OTLP/JSON spans, aggregated into dated CALLS edges by the T30 adapter's own parser

  supply-chain/         SBOMs per build (T49), repository head POMs, OSV advisories, VEX, release digests, deployments
  identity/             Keycloak realm export (T43), OPA deny rules (T44), dated grants CSV, protected resources
  legacy/               module POMs (T49), procedure catalog (dependency YAML), OTLP spans of runtime calls (T30)
  reliability/          workflows, reconciliation watermarks (JSON lines), a Prometheus scrape (T20), the Grafana
                        dashboard (T21) and the decisions taken on each workflow's data
  models/               model registry, OpenLineage column lineage, serving releases, decision processes
  datasets.yaml         the core Dataset nodes the identity and model sources point at

Scenarios: S28 (operational resilience), S29 (vulnerable package exposure), S30 (access path review), S31 (legacy
extraction impact), S32 (graph freshness: healthy infrastructure, stale data), S40 (model reassessment after a data
correction).
"""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime
from pathlib import Path

import yaml

from adapters.T20_prometheus.contract import identifier_labels, parse_text
from adapters.T21_grafana.contract import parse as parse_dashboard
from adapters.T30_opentelemetry.contract import aggregate, parse
from adapters.T43_keycloak.contract import parse_realm
from adapters.T44_opa.contract import parse_policy_data
from adapters.T49_maven.contract import parse_bom, parse_pom, parse_vex
from jobs.scenarios.harness import Bundle, Comparator, rows

TENANT = "N"
OBSERVED = "2026-06-01T00:00:00Z"
IN_FORCE = "2026-01-01T00:00:00Z"


def _env(run: str, source: str, source_id: str, **extra) -> dict:
    return {"tenant": TENANT, "source": source, "sourceId": source_id, "version": 1, "observedAt": OBSERVED,
            "effectiveFrom": IN_FORCE, "run": run, **extra}


def prepare(fixtures: Path, run: str) -> dict[str, list[dict]]:
    a = yaml.safe_load((fixtures / "architecture.yaml").read_text())
    t: dict[str, list[dict]] = {}
    t["providers"] = rows("operations", "providers", [
        _env(run, "cmdb", p["id"], id=p["id"], name=p["name"], kind=p["kind"]) for p in a["providers"]])
    t["zones"] = rows("operations", "zones", [
        _env(run, "cmdb", z["id"], id=z["id"], name=z["name"], region=z["region"]) for z in a["zones"]])
    t["hosts"] = rows("operations", "hosts", [
        _env(run, "cmdb", h["id"], id=h["id"], hostname=h["hostname"], os=h["os"], scope=h.get("scope"))
        for h in a["hosts"]])
    declared = {x["id"] for x in a["applications"]}
    apps = [_env(run, "cmdb", x["id"], id=x["id"], name=x["name"], tier=x["tier"], scope=x.get("scope"))
            for x in a["applications"]]
    t["business_services"] = rows("operations", "business_services", [
        _env(run, "cmdb", s["id"], id=s["id"], name=s["name"], criticality=s["criticality"], owner=s["owner"],
             scope=s.get("scope")) for s in a["services"]])
    rel = []
    t["rel_operated_by_zone_provider"] = rows("operations", "rel_operated_by_zone_provider", [
        _env(run, "cmdb", f"{z['id']}>{z['provider']}", fromId=z["id"], toId=z["provider"]) for z in a["zones"]])
    t["rel_in_zone_host_zone"] = rows("operations", "rel_in_zone_host_zone", [
        _env(run, "cmdb", f"{h['id']}>{h['zone']}", fromId=h["id"], toId=h["zone"]) for h in a["hosts"]])
    t["rel_runs_on_application_host"] = rows("operations", "rel_runs_on_application_host", [
        _env(run, "cmdb", f"{x['id']}>{x['host']}", fromId=x["id"], toId=x["host"]) for x in a["applications"]])
    for s in a["services"]:
        for role in ("primary", "recovery"):
            rel += [_env(run, "cmdb", f"{s['id']}>{app}", fromId=s["id"], toId=app, role=role) for app in s[role]]
    t["rel_delivered_by_business_service_application"] = rows(
        "operations", "rel_delivered_by_business_service_application", rel)
    # Trace aggregates through the T30 adapter. An application seen only in traces is an undocumented consumer: it
    # becomes an Application without a tier, never silently dropped.
    spans, meta = parse((fixtures / "traces.otlp.json").read_bytes())
    eff, _ = aggregate(spans, meta["probabilities"])
    for n in eff.nodes:
        if n["key"]["id"] not in declared:
            apps.append(_env(run, "otlp", n["key"]["id"], id=n["key"]["id"], name=n["props"]["name"]))
    t["applications"] = rows("operations", "applications", apps)
    t["rel_calls_application_application"] = rows("operations", "rel_calls_application_application", [
        {**_env(run, "otlp", r["key"]["sourceId"]), "observedAt": r["props"]["observedAt"],
         "effectiveFrom": r["props"]["effectiveFrom"], "fromId": r["from"]["key"]["id"], "toId": r["to"]["key"]["id"],
         "spanCount": r["props"]["spanCount"], "p99Ms": r["props"]["p99Ms"], "evidence": "trace"} for r in eff.rels])
    _extend(fixtures, run, t)
    return t


# ---------- S29–S32, S40 sources ----------
def _put(t: dict, table: str, records: list[dict]) -> None:
    t[table] = t.get(table, []) + rows("operations", table, records)


def _pkg_id(purl: str) -> str:
    return f"OS:{purl}"


def _pkg_label(pkg_id: str) -> str:
    """OS:pkg:maven/<group>/<artifact>@<version> → group:artifact@version (how an advisory names it)."""
    coord, version = pkg_id.removeprefix("OS:pkg:maven/").rsplit("@", 1)
    return f"{coord.replace('/', ':')}@{version}"


def _supply_chain(fx: Path, run: str, t: dict) -> None:
    """S29. Builds, images and packages from the release digests and each build's SBOM (T49); workloads and owners
    from the deployment inventory; advisories (OSV) and VEX statements (T49's CycloneDX VEX reader)."""
    sc = fx / "supply-chain"
    dep = yaml.safe_load((sc / "deployments.yaml").read_text())
    for r in t["applications"]:
        r["owner"] = dep["owners"].get(r["id"], r["owner"])
    releases = json.loads((sc / "releases.json").read_text())
    pkgs: dict[str, dict] = {}
    builds, images, built_by, includes = [], [], [], []
    for b in releases:
        at = b["finishedAt"]
        builds.append(_env(run, "release-digests", b["build"], id=b["build"], pipeline=f"{b['repo']}-release",
                           commit=b["commit"], finishedAt=at, repo=b["repo"], release=b["release"],
                           effectiveFrom=at, scope=b.get("scope")))
        images.append(_env(run, "release-digests", b["image"], id=b["image"], name=b["repo"],
                           tag=b["release"], digest=b["digest"], effectiveFrom=at, scope=b.get("scope")))
        built_by.append(_env(run, "release-digests", f"{b['image']}>{b['build']}", fromId=b["image"],
                             toId=b["build"], effectiveFrom=at))
        records, _ = parse_bom((sc / b["sbom"]).read_bytes())
        for c in records:
            if c["scope"] == "excluded" or c["depth"] is None:
                continue  # not shipped, or not reachable from the build's root: never guessed into the build
            pid = _pkg_id(c["purl"])
            pkgs.setdefault(pid, _env(run, "cyclonedx-maven", c["purl"], id=pid, name=f"{c['group']}:{c['name']}",
                                      packageVersion=c["version"], ecosystem="maven", purl=c["purl"]))
            includes.append(_env(run, "cyclonedx-maven", f"{b['build']}>{c['purl']}", fromId=b["build"], toId=pid,
                                 linkage=c["linkage"], direct=c["direct"], depScope=c["scope"], effectiveFrom=at))
    workloads, runs_image, deployed = [], [], []
    for w in dep["workloads"]:
        workloads.append(_env(run, "deployments", w["id"], id=w["id"], name=w["name"], namespace=w["namespace"],
                              replicas=w["replicas"], scope=w.get("scope")))
        deployed.append(_env(run, "deployments", f"{w['app']}>{w['id']}", fromId=w["app"], toId=w["id"]))
        for i in w["images"]:
            runs_image.append(_env(run, "deployments", f"{w['id']}>{i['image']}@{i['from']}", fromId=w["id"],
                                   toId=i["image"], effectiveFrom=i["from"], effectiveTo=i.get("to")))
    vulns, affects = [], []
    for a in json.loads((sc / "advisories.osv.json").read_text()):
        vulns.append(_env(run, "osv", a["id"], id=a["id"], title=a["summary"],
                          severity=a["database_specific"]["severity"].lower(), effectiveFrom=a["published"]))
        for aff in a["affected"]:
            group, artifact = aff["package"]["name"].split(":")
            for v in aff["versions"]:
                pid = _pkg_id(f"pkg:maven/{group}/{artifact}@{v}")
                if pid in pkgs:  # an advisory on a version nothing ships links to nothing
                    affects.append(_env(run, "osv", f"{a['id']}>{pid}", fromId=a["id"], toId=pid,
                                        effectiveFrom=a["published"]))
    vex_raw = (sc / "vex.cdx.json").read_bytes()
    vex_at = json.loads(vex_raw)["metadata"]["timestamp"]
    vex = [_env(run, "cyclonedx-vex", f"{v['vulnerability']}>{v['ref']}", fromId=v["vulnerability"],
                toId=v["ref"].removeprefix("urn:cf:app:"), status=v["status"], justification=v["justification"],
                effectiveFrom=vex_at) for v in parse_vex(vex_raw)]
    _put(t, "builds", builds)
    _put(t, "images", images)
    _put(t, "software_packages", sorted(pkgs.values(), key=lambda r: r["id"]))
    _put(t, "workloads", workloads)
    _put(t, "vulnerabilitys", vulns)
    _put(t, "rel_built_by_image_build", built_by)
    _put(t, "rel_includes_package_build_software_package", includes)
    _put(t, "rel_deployed_as_application_workload", deployed)
    _put(t, "rel_runs_image_workload_image", runs_image)
    _put(t, "rel_affects_package_vulnerability_software_package", affects)
    _put(t, "rel_vex_status_vulnerability_application", vex)


def _identity(fx: Path, run: str, t: dict) -> None:
    """S30. Users, groups (nested) and roles (composite) from the Keycloak realm export (T43's reader); dated grants
    from the joiner/mover/leaver CSV (a grant the realm does not show is an error, never silently loaded); deny rules
    from the OPA data document (T44's reader); resources from the dependency YAML."""
    idf = fx / "identity"
    realm = parse_realm((idf / "realm-export.json").read_bytes())
    gid = lambda path: f"OG{path}"
    rid = lambda name: f"ORL-{name}"
    t_users = [_env(run, "keycloak", u["id"], id=u["id"], username=u["username"]) for u in realm["users"]]
    groups = [_env(run, "keycloak", g["path"], id=gid(g["path"]), name=g["name"], path=g["path"])
              for g in realm["groups"]]
    sub = [_env(run, "keycloak", f"{g['path']}>{g['parent']}", fromId=gid(g["path"]), toId=gid(g["parent"]))
           for g in realm["groups"] if g["parent"]]
    group_roles = [_env(run, "keycloak", f"{g['path']}>{r}", fromId=gid(g["path"]), toId=rid(r))
                   for g in realm["groups"] for r in g["roles"]]
    roles = [_env(run, "keycloak", r["name"], id=rid(r["name"]), name=r["name"]) for r in realm["roles"]]
    composite = [_env(run, "keycloak", f"{r['name']}>{c}", fromId=rid(r["name"]), toId=rid(c))
                 for r in realm["roles"] for c in r["composites"]]
    members = {(u["id"], g) for u in realm["users"] for g in u["groups"]}
    direct = {(u["id"], r) for u in realm["users"] for r in u["roles"]}
    in_group, user_roles, exceptions, granted = [], [], [], set()
    for g in csv.DictReader(io.StringIO((idf / "grants.csv").read_text())):
        dates = {"effectiveFrom": g["effectiveFrom"], "effectiveTo": g["effectiveTo"] or None}
        if g["kind"] == "group":
            if (g["user"], g["target"]) not in members:
                raise ValueError(f"grants.csv {g['grantId']}: the realm export has no such membership")
            in_group.append(_env(run, "jml", g["grantId"], fromId=g["user"], toId=gid(g["target"]),
                                 grantSource=g["grantSource"], **dates))
        elif g["kind"] == "role":
            if (g["user"], g["target"]) not in direct:
                raise ValueError(f"grants.csv {g['grantId']}: the realm export has no such role mapping")
            user_roles.append(_env(run, "jml", g["grantId"], fromId=g["user"], toId=rid(g["target"]),
                                   grantSource=g["grantSource"], **dates))
            granted.add((g["user"], g["target"]))
        else:
            exceptions.append(_env(run, "jml", g["grantId"], fromId=g["user"], toId=g["target"],
                                   ticket=g["grantSource"].split(" approved by ")[0].removeprefix("ticket "),
                                   approvedBy=(g["grantSource"].split(" approved by ") + [None])[1], **dates))
    for u, r in sorted(direct - granted):  # the realm's default roles: no JML record, in force all along
        user_roles.append(_env(run, "keycloak", f"{u}>{r}", fromId=u, toId=rid(r), grantSource="realm default"))
    res = yaml.safe_load((idf / "resources.yaml").read_text())["resources"]
    resources = [_env(run, "resources", r["id"], id=r["id"], name=r["name"], sensitivity=r["sensitivity"],
                      scope=r.get("scope")) for r in res]
    role_grants = [_env(run, "resources", f"{g['role']}>{r['id']}", fromId=rid(g["role"]), toId=r["id"],
                        permission=g["permission"]) for r in res for g in r["grants"]]
    exposes = [_env(run, "resources", f"{r['id']}>{d}", fromId=r["id"], toId=d) for r in res for d in r["exposes"]]
    denied = [_env(run, "opa", d["rule"], fromId=gid(d["group"]), toId=d["resource"], rule=d["rule"])
              for d in parse_policy_data((idf / "opa-data.json").read_bytes()) if d["resource"]]
    _put(t, "identity_users", t_users)
    _put(t, "identity_groups", groups)
    _put(t, "access_roles", roles)
    _put(t, "protected_resources", resources)
    _put(t, "rel_in_group_identity_user_identity_group", in_group)
    _put(t, "rel_subgroup_of_identity_group_identity_group", sub)
    _put(t, "rel_group_has_role_identity_group_access_role", group_roles)
    _put(t, "rel_user_has_role_identity_user_access_role", user_roles)
    _put(t, "rel_composite_of_access_role_access_role", composite)
    _put(t, "rel_role_grants_access_role_protected_resource", role_grants)
    _put(t, "rel_exception_grant_identity_user_protected_resource", exceptions)
    _put(t, "rel_access_denied_identity_group_protected_resource", denied)
    _put(t, "rel_exposes_dataset_protected_resource_dataset", exposes)


def _legacy(fx: Path, run: str, t: dict) -> None:
    """S31. Modules and build dependencies from the module POMs (T49's POM reader), the procedure catalog, and
    runtime procedure calls from OTLP spans (T30's reader: service.name is the calling module, peer.service the
    procedure), dated by the day they were seen."""
    lg = fx / "legacy"
    mid = lambda artifact: f"OSM-{artifact}"
    poms = [parse_pom(p.read_bytes()) for p in sorted((lg / "modules").glob("*/pom.xml"))]
    mods = [_env(run, "maven-pom", p["artifactId"], id=mid(p["artifactId"]), name=p["artifactId"],
                 release=p["version"], scope=p["properties"].get("cf.scope")) for p in poms]
    deps = [_env(run, "maven-pom", f"{p['artifactId']}>{d['artifactId']}", fromId=mid(p["artifactId"]),
                 toId=mid(d["artifactId"]), depScope=d["scope"])
            for p in poms for d in p["dependencies"] if d["groupId"] == p["groupId"]]
    scope_of = {p["artifactId"]: p["properties"].get("cf.scope") for p in poms}
    cat = yaml.safe_load((lg / "procedures.yaml").read_text())
    procs = [_env(run, "procedure-catalog", p["id"], id=p["id"], name=p["name"],
                  schemaName=next(x["schemaName"] for x in cat["tables"] if x["id"] in p["writes"] + p["reads"]),
                  scope=scope_of[p["owner"]]) for p in cat["procedures"]]
    tables = [_env(run, "procedure-catalog", x["id"], id=x["id"], name=x["id"], schemaName=x["schemaName"],
                   scope=x.get("scope")) for x in cat["tables"]]
    owns = [_env(run, "procedure-catalog", f"{p['owner']}>{p['id']}", fromId=mid(p["owner"]), toId=p["id"])
            for p in cat["procedures"]]
    reads = [_env(run, "procedure-catalog", f"{p['id']}>r>{x}", fromId=p["id"], toId=x)
             for p in cat["procedures"] for x in p["reads"]]
    writes = [_env(run, "procedure-catalog", f"{p['id']}>w>{x}", fromId=p["id"], toId=x)
              for p in cat["procedures"] for x in p["writes"]]
    invokes = [_env(run, "procedure-catalog", f"{c['module']}>{c['procedure']}", fromId=mid(c["module"]),
                    toId=c["procedure"], evidence="static") for c in cat["static_calls"]]
    spans, meta = parse((lg / "traces.otlp.json").read_bytes())
    eff, _ = aggregate(spans, meta["probabilities"])
    for r in eff.rels:
        invokes.append({**_env(run, "otlp", r["key"]["sourceId"]), "observedAt": r["props"]["observedAt"],
                        "effectiveFrom": r["props"]["effectiveFrom"], "fromId": mid(r["from"]["key"]["id"]),
                        "toId": r["to"]["key"]["id"], "evidence": "trace", "spanCount": r["props"]["spanCount"]})
    _put(t, "code_modules", mods)
    _put(t, "stored_procedures", procs)
    _put(t, "database_tables", tables)
    _put(t, "rel_module_depends_on_code_module_code_module", deps)
    _put(t, "rel_owns_procedure_code_module_stored_procedure", owns)
    _put(t, "rel_reads_table_stored_procedure_database_table", reads)
    _put(t, "rel_writes_table_stored_procedure_database_table", writes)
    _put(t, "rel_invokes_procedure_code_module_stored_procedure", invokes)


def _iso_ms(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _reliability(fx: Path, run: str, t: dict) -> None:
    """S32. Workflows and their serving hosts (dependency YAML); the freshness SLO from the threshold of each
    workflow's reconciled-data panel in the Grafana dashboard (T21's reader, which classifies a panel by its query);
    watermarks from the reconciliation log, each in force until the next one is recorded; host `up` samples from the
    Prometheus scrape (T20's reader; series carrying identifier labels are refused)."""
    rl = fx / "reliability"
    wfs = yaml.safe_load((rl / "workflows.yaml").read_text())
    _, panels = parse_dashboard((rl / "dashboard.json").read_bytes())
    slo = {}
    for p in panels:
        if p["signal"] == "freshness" and p["thresholds"]:
            for w in wfs["workflows"]:
                if f'workflow="{w["id"]}"' in p["query"]:
                    slo[w["id"]] = int(p["thresholds"][0] // 60)
    _put(t, "hosts", [_env(run, "cmdb", h["id"], id=h["id"], hostname=h["hostname"], os=h["os"],
                           scope=h.get("scope")) for h in wfs["hosts"]])
    _put(t, "applications", [_env(run, "cmdb", a["id"], id=a["id"], name=a["name"], tier=a["tier"],
                                  scope=a.get("scope")) for a in wfs["applications"]])
    _put(t, "rel_runs_on_application_host", [_env(run, "cmdb", f"{a['id']}>{h}", fromId=a["id"], toId=h)
                                             for a in wfs["applications"] for h in a["hosts"]])
    _put(t, "graph_workflows", [_env(run, "workflows", w["id"], id=w["id"], name=w["name"],
                                     freshnessSloMinutes=slo[w["id"]], scope=w.get("scope"))
                                for w in wfs["workflows"]])
    _put(t, "rel_served_by_app_graph_workflow_application", [
        _env(run, "workflows", f"{w['id']}>{w['app']}", fromId=w["id"], toId=w["app"]) for w in wfs["workflows"]])
    scope_of = {w["id"]: w.get("scope") for w in wfs["workflows"]}
    recs = [json.loads(x) for x in (rl / "reconciliations.jsonl").read_text().splitlines() if x.strip()]
    marks, mark_for = [], []
    for r in recs:
        nxt = min((x["recordedAt"] for x in recs if x["workflow"] == r["workflow"] and x["recordedAt"] > r["recordedAt"]),
                  default=None)
        wid = f"OWM-{r['batchId']}"
        dates = {"observedAt": r["recordedAt"], "effectiveFrom": r["recordedAt"], "effectiveTo": nxt}
        marks.append(_env(run, "reconciliation-log", r["batchId"], id=wid, reconciledThrough=r["reconciledThrough"],
                          batchId=r["batchId"], scope=scope_of[r["workflow"]], **dates))
        mark_for.append(_env(run, "reconciliation-log", f"{r['batchId']}>{r['workflow']}", fromId=wid,
                             toId=r["workflow"], **dates))
    samples, sample_of = [], []
    hosts = {h["id"] for h in wfs["hosts"]}
    for s in parse_text((rl / "scrape.prom").read_bytes()):
        if s["metric"] != "up" or identifier_labels(s["labels"]) or s["labels"].get("instance") not in hosts:
            continue
        at = _iso_ms(s["timestamp"])
        sid = f"OMS:up:{s['labels']['instance']}@{at}"
        samples.append(_env(run, "prometheus", sid, id=sid, metric="up", value=s["value"], sampledAt=at,
                            observedAt=at, effectiveFrom=at))
        sample_of.append(_env(run, "prometheus", f"{sid}>host", fromId=sid, toId=s["labels"]["instance"],
                              observedAt=at, effectiveFrom=at))
    decisions, decided_in = [], []
    for d in csv.DictReader(io.StringIO((rl / "decisions.csv").read_text())):
        dates = {"observedAt": d["decidedAt"], "effectiveFrom": d["decidedAt"]}
        decisions.append(_env(run, "decisions", d["decisionId"], id=d["decisionId"], decidedAt=d["decidedAt"],
                              caseRef=d["caseRef"], scope=d["scope"] or None, **dates))
        decided_in.append(_env(run, "decisions", f"{d['decisionId']}>{d['workflow']}", fromId=d["decisionId"],
                               toId=d["workflow"], **dates))
    _put(t, "workflow_watermarks", marks)
    _put(t, "rel_watermark_for_workflow_watermark_graph_workflow", mark_for)
    _put(t, "monitor_samples", samples)
    _put(t, "rel_sample_of_host_monitor_sample_host", sample_of)
    _put(t, "workflow_decisions", decisions)
    _put(t, "rel_decided_in_workflow_decision_graph_workflow", decided_in)


def _models(fx: Path, run: str, t: dict) -> None:
    """S40. Model versions from the registry; feature → source-field lineage from OpenLineage column lineage facets
    (each output field is a feature, each input field a dataset column); serving releases (dated, with the validation
    override flag) and decision processes."""
    md = fx / "models"
    reg = json.loads((md / "registry.json").read_text())["registeredModels"]
    versions, trained, uses = [], [], []
    for m in reg:
        for v in m["versions"]:
            at = {"effectiveFrom": v["registeredAt"]}
            versions.append(_env(run, "model-registry", v["id"], id=v["id"], model=m["name"], modelVersion=v["version"],
                                 validationStatus=v["status"], scope=m.get("scope"), **at))
            trained += [_env(run, "model-registry", f"{v['id']}>{d}", fromId=v["id"], toId=d, **at)
                        for d in v["trainedOn"]]
            uses += [_env(run, "model-registry", f"{v['id']}>{f}", fromId=v["id"], toId=f, **at) for f in v["features"]]
    features, fields, field_of, derived = {}, {}, [], []
    for line in (md / "lineage.openlineage.jsonl").read_text().splitlines():
        if not line.strip():
            continue
        e = json.loads(line)
        at = {"observedAt": e["eventTime"], "effectiveFrom": e["eventTime"]}
        for out in e.get("outputs", []):
            for fid, spec in out.get("facets", {}).get("columnLineage", {}).get("fields", {}).items():
                features[fid] = _env(run, "openlineage", fid, id=fid, name=spec.get("transformationDescription"), **at)
                for i in spec["inputFields"]:
                    sfid = f"OSF:{i['name']}.{i['field']}"
                    if sfid not in fields:
                        fields[sfid] = _env(run, "openlineage", sfid, id=sfid, name=i["field"], **at)
                        field_of.append(_env(run, "openlineage", f"{sfid}>{i['name']}", fromId=sfid, toId=i["name"],
                                             **at))
                    derived.append(_env(run, "openlineage", f"{fid}>{sfid}", fromId=fid, toId=sfid, **at))
    rel = yaml.safe_load((md / "releases.yaml").read_text())
    endpoints = [_env(run, "releases", e["id"], id=e["id"], name=e["name"], scope=e.get("scope"))
                 for e in rel["endpoints"]]
    serves = [_env(run, "releases", r["id"], fromId=r["endpoint"], toId=r["model"], override=r["override"],
                   releaseId=r["id"], effectiveFrom=r["from"], effectiveTo=r.get("to")) for r in rel["releases"]]
    procs = list(csv.DictReader(io.StringIO((md / "processes.csv").read_text())))
    _put(t, "model_versions", versions)
    _put(t, "model_features", sorted(features.values(), key=lambda r: r["id"]))
    _put(t, "source_fields", sorted(fields.values(), key=lambda r: r["id"]))
    _put(t, "model_endpoints", endpoints)
    _put(t, "decision_processs", [_env(run, "processes", p["processId"], id=p["processId"], name=p["name"],
                                       owner=p["owner"], scope=p["scope"] or None) for p in procs])
    _put(t, "rel_trained_on_model_version_dataset", trained)
    _put(t, "rel_uses_feature_model_version_model_feature", uses)
    _put(t, "rel_field_of_source_field_dataset", field_of)
    _put(t, "rel_derived_from_field_model_feature_source_field", derived)
    _put(t, "rel_serves_model_model_endpoint_model_version", serves)
    _put(t, "rel_decides_with_decision_process_model_endpoint", [
        _env(run, "processes", f"{p['processId']}>{p['endpoint']}", fromId=p["processId"], toId=p["endpoint"])
        for p in procs])


def _extend(fx: Path, run: str, t: dict) -> None:
    ds = yaml.safe_load((fx / "datasets.yaml").read_text())["datasets"]
    _put(t, "ops_datasets", [_env(run, "datasets", d["id"], id=d["id"], name=d["name"]) for d in ds])
    _supply_chain(fx, run, t)
    _identity(fx, run, t)
    _legacy(fx, run, t)
    _reliability(fx, run, t)
    _models(fx, run, t)


# ---------- S28 · Operational resilience ----------
def s28_graph(ctx, p: dict) -> dict:
    out = ctx.tool("ops_service_failover", tenant=TENANT, serviceId=p["serviceId"], zoneId=p["zoneId"],
                   asOf=p["asOf"], scopes=p["scopes"])
    if not out:
        return {"visible": False}
    roles = {r["role"]: {"lost": r["lost"], "via": [x["chain"] for x in r["apps"] if x["lost"]]} for r in out}
    return {"visible": True, "lostBoth": all(roles.get(k, {}).get("lost", False) for k in ("primary", "recovery")),
            "roles": roles}


def s28_baseline(t: dict, p: dict) -> dict:
    """The CMDB's zone-only inventory: service → application → host → zone as declared today. No trace-derived calls,
    no history; the persona's scopes are applied as the CMDB's own access rules would."""
    visible = lambda r: r["scope"] in ("", *p["scopes"])
    svc = next((s for s in t["business_services"] if s["id"] == p["serviceId"] and visible(s)), None)
    if svc is None:
        return {"visible": False}
    host_zone = {r["fromId"]: r["toId"] for r in t["rel_in_zone_host_zone"]}
    app_host = {r["fromId"]: r["toId"] for r in t["rel_runs_on_application_host"]}
    roles: dict[str, dict] = {}
    for r in t["rel_delivered_by_business_service_application"]:
        if r["fromId"] != svc["id"]:
            continue
        app = r["toId"]
        lost = host_zone.get(app_host.get(app)) == p["zoneId"]
        role = roles.setdefault(r["role"], {"lost": True, "via": []})
        role["lost"] = role["lost"] and lost
        if lost:
            role["via"].append([app, app_host[app], p["zoneId"]])
    return {"visible": True, "lostBoth": all(roles.get(k, {}).get("lost", False) for k in ("primary", "recovery")),
            "roles": roles}


def s28_compare(cases: dict) -> dict:
    """README: 'Compare missed impacted services'. A miss: the truth says the service loses both paths, the method
    does not."""
    def missed(which: str) -> int:
        return sum(1 for c in cases.values() if c["truth"].get("lostBoth") and not c[which].get("lostBoth"))
    return {"graph": missed("graph"), "baseline": missed("baseline")}


BUNDLE = Bundle(name="operations", prepare=prepare)
COMPARATORS = {
    "S28": Comparator(
        "S28", graph=s28_graph, baseline=s28_baseline, compare=s28_compare, required=["T30"],
        note="Declared architecture YAML plus OTLP traces through T30. The graph finds the payments recovery path's "
             "hidden dependency on auth-svc in the failed zone; the CMDB's zone-only view misses it. Drill validation "
             "of inferred links (README) is not simulated.",
        method={"graph": "ops_service_failover: declared roles, trace-derived calls (T30) up to 3 hops, dated "
                         "validity and scopes",
                "baseline": "CMDB zone-only inventory: declared application → host → zone, current state"}),
}


# ---------- shared helpers for S29–S32, S40 ----------
def _visible(r: dict, scopes: list[str]) -> bool:
    return r["scope"] in ("", *scopes)


def _missed_false(cases: dict, key) -> dict:
    """{"missed", "false"} per method over all cases: items in the truth the method lacks, and items it adds."""
    def count(which: str) -> dict:
        missed = false = 0
        for c in cases.values():
            truth, got = key(c["truth"]), key(c[which])
            missed += len(truth - got)
            false += len(got - truth)
        return {"missed": missed, "false": false}
    return {"graph": count("graph"), "baseline": count("baseline")}


# ---------- S29 · Vulnerable package exposure ----------
def s29_graph(ctx, p: dict) -> dict:
    out = ctx.tool("ops_vulnerable_deployments", tenant=TENANT, vulnerabilityId=p["vulnerabilityId"],
                   criticality=p["criticality"], asOf=p["asOf"], scopes=p["scopes"])
    affected, unassessed = {}, {}
    for r in out:
        if r["vexStatus"] == "not_affected":
            continue  # the owner's VEX statement says the deployed copy is not exploitable
        target = affected if r["vexStatus"] == "affected" else unassessed
        item = {"service": r["serviceId"], "application": r["application"], "package": _pkg_label(r["package"]),
                "owner": r["owner"]}
        target[(item["service"], item["application"], item["package"])] = item
    order = lambda d: [d[k] for k in sorted(d)]
    return {"affected": order(affected), "unassessed": order(unassessed)}


def s29_baseline(t: dict, p: dict) -> dict:
    """Repository search: the advisory's artifact name matched as a substring in each critical service's repository
    head POM (T49's POM reader), versions as declared there. No SBOM, no transitive dependencies, no deployment
    history, no VEX: every match is reported as affected."""
    sc = BUNDLE.fixtures / "supply-chain"
    adv = next((a for a in json.loads((sc / "advisories.osv.json").read_text()) if a["id"] == p["vulnerabilityId"]),
               None)
    if adv is None or adv["published"] > p["asOf"]:
        return {"affected": [], "unassessed": []}
    found = {}
    for s in t["business_services"]:
        if s["criticality"] != p["criticality"] or not _visible(s, p["scopes"]):
            continue
        for r in t["rel_delivered_by_business_service_application"]:
            pom_path = sc / "repos" / r["toId"] / "pom.xml"
            if r["fromId"] != s["id"] or not pom_path.exists():
                continue
            pom = parse_pom(pom_path.read_bytes())
            if pom["properties"].get("cf.scope") not in (None, *p["scopes"]):
                continue
            for aff in adv["affected"]:
                artifact = aff["package"]["name"].split(":")[1]
                for d in pom["dependencies"]:
                    if artifact in d["artifactId"] and d["version"] in aff["versions"]:
                        item = {"service": s["id"], "application": r["toId"],
                                "package": f"{d['groupId']}:{d['artifactId']}@{d['version']}",
                                "owner": pom["organization"]}
                        found[(s["id"], r["toId"], item["package"])] = item
    return {"affected": [found[k] for k in sorted(found)], "unassessed": []}


def s29_compare(cases: dict) -> dict:
    """README: 'Compare missed and false affected services'. Counted on (service, application) pairs reported as
    affected."""
    return _missed_false(cases, lambda a: {(x["service"], x["application"]) for x in a["affected"]})


# ---------- S30 · Access path review ----------
def s30_graph(ctx, p: dict) -> dict:
    out = ctx.tool("ops_access_paths", tenant=TENANT, userId=p["userId"], datasetId=p["datasetId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    allowed = sorted(r["path"] for r in out if not r["deniedBy"])
    denied = sorted({rule for r in out for rule in r["deniedBy"]})
    return {"reachable": bool(allowed), "paths": allowed, "deniedBy": denied}


def s30_baseline(t: dict, p: dict) -> dict:
    """The flat entitlement export: the user's direct groups and those groups' own roles, the user's direct roles and
    any exception ever granted. No nested groups, no composite roles, no deny rules, no dates; scopes applied."""
    res_ok = {r["id"] for r in t["protected_resources"] if _visible(r, p["scopes"])}
    exposes = {(r["fromId"], r["toId"]) for r in t["rel_exposes_dataset_protected_resource_dataset"]}
    grants = [(r["fromId"], r["toId"]) for r in t["rel_role_grants_access_role_protected_resource"]]
    hits = lambda res: res in res_ok and (res, p["datasetId"]) in exposes
    paths = []
    for g in t["rel_in_group_identity_user_identity_group"]:
        if g["fromId"] != p["userId"]:
            continue
        for gr in t["rel_group_has_role_identity_group_access_role"]:
            if gr["fromId"] == g["toId"]:
                paths += [[p["userId"], g["toId"], gr["toId"], res, p["datasetId"]] for role, res in grants
                          if role == gr["toId"] and hits(res)]
    for ur in t["rel_user_has_role_identity_user_access_role"]:
        if ur["fromId"] == p["userId"]:
            paths += [[p["userId"], ur["toId"], res, p["datasetId"]] for role, res in grants
                      if role == ur["toId"] and hits(res)]
    for x in t["rel_exception_grant_identity_user_protected_resource"]:
        if x["fromId"] == p["userId"] and hits(x["toId"]):
            paths.append([p["userId"], x["toId"], p["datasetId"]])
    return {"reachable": bool(paths), "paths": sorted(paths), "deniedBy": []}


def s30_compare(cases: dict) -> dict:
    """README: 'Compare effective access paths'. Counted as wrong reachable verdicts (access the method grants that
    is not effective, or misses)."""
    def wrong(which: str) -> int:
        return sum(1 for c in cases.values() if c[which]["reachable"] != c["truth"]["reachable"])
    return {"graph": wrong("graph"), "baseline": wrong("baseline")}


# ---------- S31 · Legacy extraction impact ----------
def s31_graph(ctx, p: dict) -> dict:
    kw = {"tenant": TENANT, "asOf": p["asOf"], "scopes": p["scopes"]}
    if not ctx.tool("ops_module_visible", moduleId=p["moduleId"], **kw):
        return {"visible": False}
    consumers = [r["consumer"] for r in ctx.tool("ops_extraction_impact", moduleId=p["moduleId"], **kw)]
    cycles = [c for c in consumers
              if p["moduleId"] in {r["consumer"] for r in ctx.tool("ops_extraction_impact", moduleId=c, **kw)}]
    return {"visible": True, "consumers": consumers, "cycles": cycles}


def s31_baseline(t: dict, p: dict) -> dict:
    """The Maven reactor's view: module POM dependencies only (T49's POM reader). No procedure calls, no shared
    tables, no traces."""
    mod = next((m for m in t["code_modules"] if m["id"] == p["moduleId"] and _visible(m, p["scopes"])), None)
    if mod is None:
        return {"visible": False}
    deps = {(r["fromId"], r["toId"]) for r in t["rel_module_depends_on_code_module_code_module"]}
    consumers = sorted(a for a, b in deps if b == p["moduleId"])
    return {"visible": True, "consumers": consumers, "cycles": sorted(c for c in consumers if (p["moduleId"], c) in deps)}


def s31_compare(cases: dict) -> dict:
    """README: 'Compare missed dependencies'. Counted as consumers of the module the method does not report."""
    def missed(which: str) -> int:
        return sum(len(set(c["truth"].get("consumers", [])) - set(c[which].get("consumers", [])))
                   for c in cases.values())
    return {"graph": missed("graph"), "baseline": missed("baseline")}


# ---------- S32 · Graph freshness ----------
def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _stale(row: dict, at: str) -> bool:
    if row["reconciledThrough"] is None:
        return True
    return (_ts(at) - _ts(row["reconciledThrough"])).total_seconds() / 60 > row["sloMinutes"]


def s32_graph(ctx, p: dict) -> dict:
    kw = {"tenant": TENANT, "workflowId": p["workflowId"], "scopes": p["scopes"]}
    out = ctx.tool("ops_workflow_freshness", asOf=p["asOf"], **kw)
    if not out:
        return {"visible": False}
    r = out[0]
    stale = 0
    for d in r["decisions"]:  # each decision judged on the watermark in force when it was taken
        at = ctx.tool("ops_workflow_freshness", asOf=d["decidedAt"], **kw)[0]
        stale += _stale(at, d["decidedAt"])
    return {"visible": True, "infraHealthy": bool(r["hosts"]) and all(h["up"] == 1 for h in r["hosts"]),
            "dataStale": _stale(r, p["asOf"]), "staleDecisions": stale}


def s32_baseline(t: dict, p: dict) -> dict:
    """The monitoring view: hosts' `up` (T20's reader over the scrape) and the dashboard's 'Workflow freshness' panel,
    which measures the scheduler's last-success heartbeat (T21's reader finds its threshold). A run that reconciled
    nothing new still counts as a success."""
    wf = next((w for w in t["graph_workflows"] if w["id"] == p["workflowId"] and _visible(w, p["scopes"])), None)
    if wf is None:
        return {"visible": False}
    rl = BUNDLE.fixtures / "reliability"
    scrape = parse_text((rl / "scrape.prom").read_bytes())
    _, panels = parse_dashboard((rl / "dashboard.json").read_bytes())
    slo_s = next(x["thresholds"][0] for x in panels if "cf_workflow_last_success_timestamp_seconds" in x["query"])
    beat = next(s["value"] for s in scrape if s["metric"] == "cf_workflow_last_success_timestamp_seconds"
                and s["labels"].get("workflow") == wf["id"])
    app = next(r["toId"] for r in t["rel_served_by_app_graph_workflow_application"] if r["fromId"] == wf["id"])
    hosts = {r["toId"] for r in t["rel_runs_on_application_host"] if r["fromId"] == app}
    up = [s["value"] for s in scrape if s["metric"] == "up" and s["labels"].get("instance") in hosts]
    stale = lambda at: _ts(at).timestamp() - beat > slo_s
    decided = {r["fromId"] for r in t["rel_decided_in_workflow_decision_graph_workflow"] if r["toId"] == wf["id"]}
    decisions = [d for d in t["workflow_decisions"] if d["id"] in decided and _visible(d, p["scopes"])
                 and _ts(d["decidedAt"]) <= _ts(p["asOf"])]
    return {"visible": True, "infraHealthy": bool(up) and all(v == 1 for v in up), "dataStale": stale(p["asOf"]),
            "staleDecisions": sum(stale(d["decidedAt"]) for d in decisions)}


def s32_compare(cases: dict) -> dict:
    """README: 'Compare detected stale decisions'. Counted as decisions taken on stale data the method misses."""
    def missed(which: str) -> int:
        return sum(max(c["truth"].get("staleDecisions", 0) - c[which].get("staleDecisions", 0), 0)
                   for c in cases.values())
    return {"graph": missed("graph"), "baseline": missed("baseline")}


# ---------- S40 · Model reassessment after a data correction ----------
def s40_graph(ctx, p: dict) -> dict:
    out = ctx.tool("ops_model_reassessment", tenant=TENANT, correctedId=p["correctedId"], asOf=p["asOf"],
                   scopes=p["scopes"])
    return {"items": [{"process": r["process"], "modelVersion": r["modelVersion"], "endpoint": r["endpoint"],
                       "override": r["override"]} for r in out]}


def s40_baseline(t: dict, p: dict) -> dict:
    """The model register: each process's registered model, its latest version, and the datasets and features that
    version lists. No column lineage, no serving history: the latest registered version is assumed to be live."""
    reg = json.loads((BUNDLE.fixtures / "models" / "registry.json").read_text())["registeredModels"]
    items = []
    for m in reg:
        if m.get("scope") not in (None, *p["scopes"]):
            continue
        latest = max(m["versions"], key=lambda v: int(v["version"]))
        if p["correctedId"] in latest["trainedOn"] + latest["features"]:
            items += [{"process": dp, "modelVersion": latest["id"], "endpoint": None, "override": None}
                      for dp in m["usedBy"]]
    return {"items": sorted(items, key=lambda x: (x["process"], x["modelVersion"]))}


def s40_compare(cases: dict) -> dict:
    """README: 'Compare missed models and decisions'. Counted on (decision process, model version) pairs."""
    return _missed_false(cases, lambda a: {(x["process"], x["modelVersion"]) for x in a["items"]})


COMPARATORS.update({
    "S29": Comparator(
        "S29", graph=s29_graph, baseline=s29_baseline, compare=s29_compare, required=["T49"],
        note="SBOMs per build through T49, release digests, dated deployments, OSV advisories and CycloneDX VEX. The "
             "graph finds the transitive copy deployed under trading-api and keeps trading-dr as unassessed rather "
             "than exploitable (presence alone is not exploitability); repository search flags the wrong service "
             "and a look-alike artifact. No live scanner or registry is involved.",
        method={"graph": "ops_vulnerable_deployments: advisory → package ← build ← image ← workload (dated) ← "
                         "application ← critical service, with VEX status; scopes",
                "baseline": "repository search: advisory artifact name in head POM dependencies, every match "
                            "affected"}),
    "S30": Comparator(
        "S30", graph=s30_graph, baseline=s30_baseline, compare=s30_compare, required=["T43", "T44"],
        note="Keycloak realm export through T43 (nested groups, composite roles), dated JML grants and OPA deny rules "
             "through T44. The graph finds the nested-group composite path, applies the contractor deny rule and "
             "the expired exception; the flat export gets three verdicts wrong. Not checked against a live IdP.",
        method={"graph": "ops_access_paths: group nesting ≤4, composite roles ≤3, direct roles, dated exceptions, "
                         "deny rules; scopes",
                "baseline": "flat entitlement export: direct groups' own roles, direct roles, exceptions, undated"}),
    "S31": Comparator(
        "S31", graph=s31_graph, baseline=s31_baseline, compare=s31_compare, required=["T30", "T49"],
        note="Module POMs through T49, the procedure catalog and runtime calls from OTLP spans through T30. The graph "
             "finds the month-end runtime caller and the shared-table cycle with recon; the Maven reactor sees only "
             "the build dependency. Static analysis of real code is not simulated.",
        method={"graph": "ops_extraction_impact: build dependencies, procedure calls (static and dated traces), "
                         "shared tables; cycles by calling it per consumer",
                "baseline": "Maven reactor: module POM dependencies only"}),
    "S32": Comparator(
        "S32", graph=s32_graph, baseline=s32_baseline, compare=s32_compare, required=["T20", "T21"],
        note="Prometheus scrape through T20, the Grafana dashboard through T21 (SLO from the reconciled-data panel), "
             "a reconciliation watermark log and the decisions taken. The graph separates healthy hosts from a stuck "
             "watermark and counts decisions taken on stale data; the heartbeat panel stays green. Not run against "
             "a live Prometheus.",
        method={"graph": "ops_workflow_freshness: watermark in force at asOf and at each decision, SLO, host up",
                "baseline": "monitoring view: host up and the scheduler's last-success heartbeat panel"}),
    "S40": Comparator(
        "S40", graph=s40_graph, baseline=s40_baseline, compare=s40_compare, required=[],
        note="Model registry, OpenLineage column lineage (read by the loader itself, no adapter), dated serving "
             "releases and decision processes. The graph finds the model reached only through feature lineage and "
             "the version actually served under override; the register points at the latest version.",
        method={"graph": "ops_model_reassessment: dataset or feature → (field → feature) → model version → dated "
                         "serving release → decision process; scopes",
                "baseline": "model register: latest version's listed datasets and features, assumed live"}),
})
