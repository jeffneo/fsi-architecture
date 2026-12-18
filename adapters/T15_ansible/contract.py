"""T15 Ansible: inventory YAML member, role, certRef (README T15).

Source: an Ansible YAML inventory of the Neo4j cluster, or the same inventory resolved by
`ansible-inventory --list` (JSON with _meta.hostvars). Group variables are inherited the way Ansible resolves them
(parent group, child group, host); vault-encrypted values (`!vault`, or `__ansible_vault` in the JSON) are never
decrypted or copied.
Normalized: one record per cluster member: member, groups, role, zone, certRef, cluster.
Effect: operational only. The inventory carries no observation time, and the operations bundle has no property for a
member's role or certificate reference (proposed: Host.clusterRole, Host.certRef).
Outcome: the rolling-change plan (secondaries first, then primaries, in batches of rolling_serial, with or without a
readiness gate between batches: README "check cluster readiness between steps"), members without a certificate
reference, and secrets kept in the inventory instead of a secret store (variable names and hosts only, never values:
README "keep secrets outside inventory").

Live (service): ansible-core 2.22.1 in a Python 3.13.18 container resolves the happy inventory with
`ansible-inventory --list`; the adapter on Ansible's JSON must equal expected/happy.json.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
SECRET_NAME = re.compile(r"pass(word|wd)?$|secret|token|private_key|api_key", re.IGNORECASE)
ROLE_ORDER = {"secondary": 0, "primary": 1}


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_constructor("!vault", lambda loader, n: {"__ansible_vault": loader.construct_scalar(n)})


def _from_yaml(doc: dict) -> tuple[dict, dict]:
    """(hostvars, groups per host) resolved like Ansible: ancestors' vars first, then the group's, then the host's."""
    hostvars: dict[str, dict] = {}
    groups: dict[str, set] = {}

    def walk(name: str, body: dict | None, inherited: dict, path: list[str]):
        body = body or {}
        merged = {**inherited, **(body.get("vars") or {})}
        here = [*path, name] if name != "all" else path
        for h, hv in (body.get("hosts") or {}).items():
            hostvars[h] = {**hostvars.get(h, {}), **merged, **(hv or {})}
            groups.setdefault(h, set()).update(here)
        for child, cbody in (body.get("children") or {}).items():
            walk(child, cbody, merged, here)
    walk("all", doc.get("all"), {}, [])
    return hostvars, groups


def _from_json(doc: dict) -> tuple[dict, dict]:
    hostvars = doc["_meta"]["hostvars"]
    groups: dict[str, set] = {h: set() for h in hostvars}

    def walk(g: str, path: list[str]):
        body = doc.get(g, {})
        here = [*path, g] if g not in ("all", "ungrouped") else path
        for h in body.get("hosts", []):
            groups.setdefault(h, set()).update(here)
        for c in body.get("children", []):
            walk(c, here)
    walk("all", [])
    return hostvars, groups


def _is_secret(name: str, value) -> bool:
    if isinstance(value, dict) and "__ansible_vault" in value:
        return False                       # encrypted with ansible-vault: acceptable
    if isinstance(value, str) and "PRIVATE KEY" in value:
        return True
    return bool(SECRET_NAME.search(name)) and isinstance(value, str) and not value.startswith("vault:")


def exchange(raw: bytes, case: str) -> Exchange:
    text = raw.decode()
    doc = json.loads(text) if text.lstrip().startswith("{") else yaml.load(text, Loader=_Loader)
    hostvars, groups = _from_json(doc) if "_meta" in doc else _from_yaml(doc)
    normalized, secrets, vaulted, missing_cert = [], {}, set(), []
    for h in sorted(hostvars):
        hv = hostvars[h]
        normalized.append({"member": h, "groups": sorted(groups.get(h, set())), "role": hv.get("neo4j_role"),
                           "zone": hv.get("zone"), "certRef": hv.get("cert_ref"), "cluster": hv.get("neo4j_cluster")})
        for k, v in hv.items():
            if _is_secret(k, v):
                secrets.setdefault(k, []).append(h)
            elif isinstance(v, dict) and "__ansible_vault" in v:
                vaulted.add(k)
        if not hv.get("cert_ref"):
            missing_cert.append(h)
    serial = max((int(hostvars[h].get("rolling_serial", 1)) for h in hostvars), default=1)
    gate = all(hostvars[h].get("readiness_check") for h in hostvars)
    order = sorted(normalized, key=lambda r: (ROLE_ORDER.get(r["role"], 2), r["member"]))
    batches = [[r["member"] for r in order[i:i + serial]] for i in range(0, len(order), serial)]
    problems = []
    if serial > 1:
        problems.append(f"{serial} members change at once (rolling_serial {serial})")
    if not gate:
        problems.append("no readiness check between batches")
    if secrets:
        problems.append("secrets kept in inventory")
    if missing_cert:
        problems.append("members without a certificate reference")
    outcome = {"members": len(normalized),
               "rollingPlan": {"serial": serial, "readinessGate": gate, "batches": batches},
               "membersWithoutCertRef": missing_cert,
               "secretsInInventory": [{"var": k, "hosts": sorted(v)} for k, v in sorted(secrets.items())],
               "vaultEncryptedVars": sorted(vaulted), "problems": problems}
    return Exchange(normalized=normalized, effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    out = env.exec("ansible", "ansible-inventory", "-i", "/inv/happy.inventory.yml", "--list")
    version = re.search(r"core (\d+\.\d+\.\d+)", env.exec("ansible", "ansible", "--version")).group(1)
    return LiveResult(version=version, exchange=exchange(out.encode(), "happy"),
                      detail={"command": "ansible-inventory --list", "jsonBytes": len(out)})


CONTRACT = Contract(
    id="T15",
    source_format="Ansible YAML inventory (or its ansible-inventory --list JSON) with neo4j_role, zone, cert_ref, "
                  "rolling_serial and readiness_check variables",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.inventory.yml",
                "Four members of graph-prod with role, zone and certificate references inherited and set the way "
                "Ansible resolves them; the rolling plan changes the secondary first, then each primary alone, with "
                "a readiness gate between batches; no secret is kept in the inventory."),
           Case("edge", "fixtures/edge.inventory.yml",
                "README acceptance (readiness between steps; secrets outside inventory): rolling_serial 2 with no "
                "readiness check, a plaintext neo4j_password on the cluster group and a private key inlined on "
                "t15-core-2 (which also lacks a cert_ref) are reported by name only; the vault-encrypted token is "
                "accepted. Executing the rollout against live members remains for a real cluster.")],
    exchange=exchange,
    live=Live(kind="service", version="2.22.1", check=live_check, compose="live/compose.yml", compare="exact",
              note="python:3.13.18-alpine with pip ansible-core==2.22.1; ansible-inventory --list on the happy "
                   "inventory"),
    activation="Run `ansible-inventory -i <inventory> --list` in the configuration repository's CI (vault password "
               "not needed: encrypted values stay encrypted) and feed the JSON to the adapter before a rollout.",
    upstream="ansible-core 2.22.1",
    license="GPL-3.0-or-later",
)
