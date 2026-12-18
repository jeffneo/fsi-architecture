"""T48 OpenTofu: HCL network, volume and zone → sanitized plan JSON (README T48).

Source: `tofu show -json <planfile>` (plan JSON format 1.2). The fixture configurations (live/happy, live/edge) model
the graph deployment's networks, volumes and admin secret with the built-in terraform_data resource, whose `input`
carries kind, role, zone, CIDR and route table; a real deployment's provider resources map onto the same projection
(activation). Plan JSON copies every variable value, sensitive ones included, and resources' sensitive attributes:
the adapter reads only the non-sensitive attributes it needs and reports the paths of sensitive ones, never values.
Normalized: one record per resource change: address, kind, role, zone, actions, CIDR, route table, sensitive paths.
Effect: operational only. Outcome: change counts; whether the primary and backup networks are independent (different
zone, different route table, non-overlapping CIDR: the README discovery question); persistent resources the plan
deletes or replaces; secrets that would be written to state (sensitive resource attributes and sensitive variables
whose values the plan file carries).

Live (service): OpenTofu 1.10.7 in its container plans live/happy/main.tf and prints the plan JSON; the adapter on that
output must equal expected/happy.json.
"""

from __future__ import annotations

import ipaddress
import json
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
PERSISTENT = {"volume"}


def _sensitive_paths(mask, prefix: str = "") -> list[str]:
    if mask is True:
        return [prefix]
    out = []
    if isinstance(mask, dict):
        for k, v in mask.items():
            out += _sensitive_paths(v, f"{prefix}.{k}" if prefix else k)
    elif isinstance(mask, list):
        for i, v in enumerate(mask):
            out += _sensitive_paths(v, f"{prefix}[{i}]")
    return out


def _attrs(rc: dict) -> dict:
    """The resource's projection attributes, from after (or before, for a delete), skipping sensitive keys."""
    ch = rc["change"]
    values = ch.get("after") or ch.get("before") or {}
    sens = ch.get("after_sensitive") if ch.get("after") else ch.get("before_sensitive")
    if rc["type"] == "terraform_data":
        values = values.get("input") or {}
        sens = (sens or {}).get("input") if isinstance(sens, dict) else sens
    if sens is True:
        return {}
    return {k: v for k, v in values.items() if not (isinstance(sens, dict) and sens.get(k) is True)}


def exchange(raw: bytes, case: str) -> Exchange:
    plan = json.loads(raw)
    normalized = []
    for rc in plan.get("resource_changes", []):
        if rc.get("mode") != "managed":
            continue
        a = _attrs(rc)
        ch = rc["change"]
        normalized.append({"address": rc["address"], "kind": a.get("kind"), "role": a.get("role"),
                           "zone": a.get("zone"), "actions": ch["actions"], "cidr": a.get("cidr"),
                           "routeTable": a.get("route_table"),
                           "sensitivePaths": sorted(_sensitive_paths(ch.get("after_sensitive")))})
    normalized.sort(key=lambda r: r["address"])
    counts: dict[str, int] = {}
    for r in normalized:
        key = "replace" if set(r["actions"]) == {"delete", "create"} else r["actions"][0]
        counts[key] = counts.get(key, 0) + 1
    nets = {r["role"]: r for r in normalized if r["kind"] == "network" and r["actions"] != ["delete"]}
    independence = None
    if {"primary", "backup"} <= set(nets):
        p, b = nets["primary"], nets["backup"]
        overlap = bool(p["cidr"] and b["cidr"] and ipaddress.ip_network(p["cidr"]).overlaps(
            ipaddress.ip_network(b["cidr"])))
        reasons = ([f"same zone {p['zone']}"] if p["zone"] == b["zone"] else []) + \
            ([f"same route table {p['routeTable']}"] if p["routeTable"] == b["routeTable"] else []) + \
            ([f"CIDR {b['cidr']} overlaps {p['cidr']}"] if overlap else [])
        independence = {"primary": p["address"], "backup": b["address"], "independent": not reasons,
                        "reasons": reasons}
    destructive = [{"address": r["address"], "actions": r["actions"]} for r in normalized
                   if r["kind"] in PERSISTENT and "delete" in r["actions"]]
    conf_vars = plan.get("configuration", {}).get("root_module", {}).get("variables", {})
    sensitive_vars = sorted(k for k, v in conf_vars.items() if v.get("sensitive") and k in plan.get("variables", {}))
    outcome = {
        "formatVersion": plan.get("format_version"), "tofuVersion": plan.get("terraform_version"),
        "changes": dict(sorted(counts.items())), "networkIndependence": independence,
        "persistentDeletes": destructive,
        "secretsInState": sorted(r["address"] for r in normalized if r["sensitivePaths"]),
        "sensitiveVariablesInPlan": sensitive_vars,
        "safeToApply": not destructive and not any(r["sensitivePaths"] for r in normalized)
        and bool(independence and independence["independent"]),
    }
    return Exchange(normalized=normalized, effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    script = ("rm -rf /tmp/w && cp -r /cfg /tmp/w && cd /tmp/w && tofu init -input=false -no-color >/dev/null && "
              "tofu plan -input=false -no-color -out=p.bin >/dev/null && tofu show -json p.bin")
    out = env.exec("tofu", "sh", "-c", script, timeout=300)
    version = json.loads(env.exec("tofu", "tofu", "version", "-json"))["terraform_version"]
    return LiveResult(version=version, exchange=exchange(out.encode(), "happy"),
                      detail={"planJsonBytes": len(out), "config": "live/happy/main.tf"})


CONTRACT = Contract(
    id="T48",
    source_format="OpenTofu plan JSON (tofu show -json, format_version 1.2)",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.plan.json",
                "A fresh plan of the approved deployment: primary and backup networks in different zones with their "
                "own route tables and non-overlapping CIDRs (independent), volumes with prevent_destroy, the admin "
                "credential passed only as a secret-store reference: five creates, safe to apply."),
           Case("edge", "fixtures/edge.plan.json",
                "README acceptance (no secrets in state, protect persistent resources): planned against the applied "
                "happy state, the backup network now shares the primary's zone, route table and address space (not "
                "independent); the backup volume lost prevent_destroy and its zone change replaces it (delete then "
                "create); the admin password is passed as a value: sensitive in the plan but still stored in state, "
                "and its variable's value is in the plan file. No sensitive value appears in the adapter's output.")],
    exchange=exchange,
    live=Live(kind="service", version="1.10.7", check=live_check, compose="live/compose.yml", compare="exact",
              note="ghcr.io/opentofu/opentofu:1.10.7: tofu init, plan and show -json on live/happy/main.tf"),
    activation="In the deployment pipeline run `tofu plan -out=plan.bin && tofu show -json plan.bin` and feed the "
               "JSON to the adapter before apply; map provider resources (subnets, route tables, volumes) to kind, "
               "role, zone, cidr and route_table, e.g. from tags. Never store the raw plan JSON: it carries sensitive "
               "variable values.",
    upstream="OpenTofu 1.10.7 (plan JSON format 1.2)",
    license="MPL-2.0",
)
