"""T67 KVM: virtualization inventory JSON vm, host, zone, observedAt (README T67).

Source: the inventory collector's records, one per hypervisor visit: hypervisor, failure zone, observation time and
the libvirt domain XML of each running guest (`virsh dumpxml`), whose <metadata> carries the placement labels
(database and replica role) in a firm namespace.
Normalized: one record per VM at its latest observed placement: vm, uuid, hypervisor, zone, observedAt, db, role,
vCPUs, memory, and the hypervisor it was seen on before, if it moved.
Effect (operations bundle): Host nodes for hypervisors (bare metal) and guests (kvm), Zone, IN_ZONE for both (a
guest's zone is its hypervisor's), Application per database RUNS_ON its guests. The guest → hypervisor placement
itself has no relationship in the bundle (proposed: (:Host)-[:PLACED_ON]->(:Host)); it is in the normalized records.
Outcome: recovery replicas co-located with a primary of the same database (same hypervisor or zone: README value
"detect co-located recovery replicas"), primaries sharing a zone, live migrations (the same uuid on another
hypervisor later: README "refresh after live migration"), and placements not re-observed within 24 hours of the
newest observation ("when was placement last verified?"; they need independent verification).

Live: none here (see live_blocker).
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, node, rel

HERE = Path(__file__).parent
RUN = "x-t67"
TENANT = "N"
SOURCE = "libvirt"
NS = "{https://connected-finance.example/xmlns/placement/1.0}"
STALE = timedelta(hours=24)


def _domain(xml: str) -> dict:
    d = ET.fromstring(xml)
    p = d.find(f"metadata/{NS}placement")
    mem = d.find("memory")
    kib = int(mem.text) * {"KiB": 1, "MiB": 1024, "GiB": 1024 * 1024}[mem.get("unit", "KiB")]
    return {"vm": d.findtext("name"), "uuid": d.findtext("uuid"), "type": d.get("type"),
            "db": p.get("db") if p is not None else None, "role": p.get("role") if p is not None else None,
            "vcpu": int(d.findtext("vcpu")), "memoryMiB": kib // 1024}


def exchange(raw: bytes, case: str) -> Exchange:
    recs = json.loads(raw)
    seen: dict[str, list[dict]] = {}
    hypervisors = {}
    for r in recs:
        hypervisors[r["hypervisor"]] = max(hypervisors.get(r["hypervisor"], ("", r["zone"])), (r["observedAt"], r["zone"]))
        for xml in r["domains"]:
            dm = _domain(xml)
            seen.setdefault(dm["uuid"], []).append({**dm, "hypervisor": r["hypervisor"], "zone": r["zone"],
                                                     "observedAt": r["observedAt"]})
    newest = max(datetime.fromisoformat(r["observedAt"]) for r in recs)
    normalized, migrations = [], []
    for uuid, obs in seen.items():
        obs.sort(key=lambda o: o["observedAt"])
        last = obs[-1]
        prev = next((o["hypervisor"] for o in reversed(obs[:-1]) if o["hypervisor"] != last["hypervisor"]), None)
        if prev:
            migrations.append({"vm": last["vm"], "from": prev, "to": last["hypervisor"], "seenAt": last["observedAt"]})
        normalized.append({"vm": last["vm"], "uuid": uuid, "hypervisor": last["hypervisor"], "zone": last["zone"],
                           "observedAt": last["observedAt"], "db": last["db"], "role": last["role"],
                           "vcpu": last["vcpu"], "memoryMiB": last["memoryMiB"], "previousHypervisor": prev})
    normalized.sort(key=lambda v: v["vm"])
    co_located, shared_zone = [], []
    for v in normalized:
        if v["role"] != "recovery":
            continue
        for p in normalized:
            if p["db"] == v["db"] and p["role"] == "primary":
                if p["hypervisor"] == v["hypervisor"]:
                    co_located.append({"recovery": v["vm"], "primary": p["vm"], "shared": "hypervisor",
                                       "where": v["hypervisor"]})
                elif p["zone"] == v["zone"]:
                    co_located.append({"recovery": v["vm"], "primary": p["vm"], "shared": "zone", "where": v["zone"]})
    prim: dict[tuple, list[str]] = {}
    for p in normalized:
        if p["role"] == "primary":
            prim.setdefault((p["db"], p["zone"]), []).append(p["vm"])
    shared_zone = [{"db": db, "zone": z, "primaries": sorted(vs)} for (db, z), vs in sorted(prim.items()) if len(vs) > 1]
    stale = sorted(v["vm"] for v in normalized if newest - datetime.fromisoformat(v["observedAt"]) > STALE)
    outcome = {"vms": len(normalized), "hypervisors": len(hypervisors),
               "lastVerified": {v["vm"]: v["observedAt"] for v in normalized},
               "coLocatedRecovery": co_located, "primariesSharingZone": shared_zone,
               "liveMigrations": migrations, "staleNeedsVerification": stale}
    return Exchange(normalized=normalized, effect=_effect(normalized, hypervisors), outcome=outcome)


def _effect(vms: list[dict], hypervisors: dict) -> Effect:
    eff = Effect()

    def k(i):
        return {"tenant": TENANT, "id": i}

    def envelope(at, sid):
        return {"source": SOURCE, "sourceId": sid, "version": 1, "observedAt": at, "effectiveFrom": at, "run": RUN}

    def r(type_, a, b, sid, at):
        eff.rels.append(rel(type_, a, b, {"tenant": TENANT, "source": SOURCE, "sourceId": sid, "version": 1},
                            observedAt=at, effectiveFrom=at, run=RUN))
    zones = {}
    for hv, (at, z) in sorted(hypervisors.items()):
        zones[z] = max(zones.get(z, ""), at)
        eff.nodes.append(node("Host", k(hv), hostname=hv, virtualization="bare-metal", **envelope(at, hv)))
        r("IN_ZONE", ("Host", k(hv)), ("Zone", k(f"T67-{z}")), f"{hv}@{z}", at)
    for z, at in sorted(zones.items()):
        eff.nodes.append(node("Zone", k(f"T67-{z}"), name=z, region=re.sub(r"-hall-.*$", "", z), **envelope(at, z)))
    dbs = {}
    for v in vms:
        at = v["observedAt"]
        eff.nodes.append(node("Host", k(v["vm"]), hostname=v["vm"], virtualization="kvm", **envelope(at, v["uuid"])))
        r("IN_ZONE", ("Host", k(v["vm"])), ("Zone", k(f"T67-{v['zone']}")), f"{v['uuid']}@{v['zone']}", at)
        if v["db"]:
            dbs[v["db"]] = max(dbs.get(v["db"], ""), at)
            r("RUNS_ON", ("Application", k(f"T67-{v['db']}")), ("Host", k(v["vm"])), f"{v['db']}/{v['uuid']}", at)
    for db, at in sorted(dbs.items()):
        eff.nodes.append(node("Application", k(f"T67-{db}"), name=db, **envelope(at, db)))
    eff.nodes.sort(key=lambda n: (n["label"], n["key"]["id"]))
    eff.rels.sort(key=lambda x: (x["type"], x["key"]["sourceId"]))
    return eff


CONTRACT = Contract(
    id="T67",
    source_format="Inventory JSON per hypervisor visit (hypervisor, zone, observedAt) carrying libvirt domain XML "
                  "(virsh dumpxml) with placement labels in <metadata>",
    ontology="operations",
    cases=[Case("happy", "fixtures/happy.inventory.json",
                "Three graph-prod primaries on three hypervisors in three halls, observed the same morning; the "
                "recovery replica t67-graph-dr-1 sits on the same hypervisor as primary core-3, the co-location the "
                "README asks to detect."),
           Case("edge", "fixtures/edge.inventory.json",
                "README acceptance (refresh after live migration; verify placement independently): dr-1 was seen on "
                "t67-hv-c1 on 14 December and on t67-hv-a1 a day later, so the later placement wins and the "
                "migration is reported (it is now beside core-1); core-3 was last observed on 1 December, more than "
                "24 hours before the newest visit, so its placement needs independent verification, and it shares "
                "hall dc1-hall-b with core-2. Verifying placement against the hypervisors themselves needs KVM "
                "hosts.")],
    exchange=exchange,
    live=None,
    live_blocker="KVM needs Linux with /dev/kvm. This machine is an Apple silicon Mac: macOS has no KVM, and Docker "
                 "Desktop's Linux VM does not expose /dev/kvm or nested virtualization to containers, so libvirtd "
                 "cannot define or run a KVM domain here (a libvirt container could only run QEMU TCG emulation, "
                 "which is not KVM). Not attempted beyond that check; the fixture is libvirt 11.9 domain XML.",
    activation="Have the inventory collector run `virsh list --uuid` and `virsh dumpxml <uuid>` on every hypervisor "
               "(read-only libvirt connection) on a schedule and after every migration event, label guests with "
               "the placement metadata element, and send one record per hypervisor visit.",
    upstream="libvirt 11.9 domain XML; KVM/QEMU 9.2",
    license="GPL-2.0 (KVM, Linux kernel); LGPL-2.1-or-later (libvirt)",
)
