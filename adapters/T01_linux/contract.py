"""T01 Linux: host inventory JSON host, zone, disk, db (README T01).

Source: one collector record per database host, made of the hosts' own outputs: /etc/os-release, `uname -r`,
`lsblk -J -b -o NAME,SIZE,TYPE,ROTA`, `df -PT <dataPath>` and `systemd-detect-virt`, plus the collector's labels for
the host (zone, database and member name) and its collection time.
Normalized: one record per host: hostname, zone, region, db, member, OS, kernel, data device, filesystem, size, usage,
whether the data path is persistent and whether its disk is rotational.
Effect (operations bundle): Host, Zone and Application (the database) nodes; IN_ZONE and RUNS_ON.
Outcome: the README design question "which replicas share a physical failure domain?": members of one database in the same
zone, databases that lose their majority if one zone fails, data paths on non-persistent storage, and hosts rejected
because they carry no zone.

Live (service): five Debian 13.8 containers, labelled like the happy fixture's hosts, each with a volume at /data. The
check runs the same commands inside each, builds the inventory from their real output and runs the adapter. Kernels,
disk sizes and devices are the Docker VM's, so the comparison is on the outcome (failure domains, quorum, persistence,
rejections), not on the per-host records.
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t01"
TENANT = "N"
SOURCE = "linux-inventory"
EPHEMERAL_FS = {"tmpfs", "ramfs", "overlay", "squashfs"}
VIRT = {"none": "bare-metal", "kvm": "kvm", "qemu": "kvm", "vmware": "vmware", "amazon": "cloud", "google": "cloud",
        "microsoft": "cloud", "oracle": "cloud"}


def _os_release(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        k, _, v = line.partition("=")
        if k and v:
            out[k.strip()] = shlex.split(v)[0] if v.strip() else ""
    return out


def _df(text: str) -> dict:
    line = text.strip().splitlines()[-1].split()
    dev, fs, kb, used = line[0], line[1], int(line[2]), int(line[3])
    return {"device": dev, "fs": fs, "sizeBytes": kb * 1024, "usedPct": round(used * 100 / kb, 1) if kb else 0.0}


def _disk(lsblk: dict, device: str) -> dict | None:
    name = device.rsplit("/", 1)[-1]

    def walk(devs, parent=None):
        for d in devs or []:
            if d["name"] == name:
                return d, parent
            hit = walk(d.get("children"), d)
            if hit:
                return hit
        return None
    hit = walk(lsblk.get("blockdevices"))
    if not hit:
        return None
    d, parent = hit
    return {"rota": bool(d.get("rota", parent.get("rota") if parent else False))}


def _region(zone: str) -> str:
    return re.sub(r"[a-z]$", "", zone)


def normalize(h: dict) -> dict:
    osr = _os_release(h["osRelease"])
    df = _df(h["df"])
    disk = _disk(h["lsblk"], df["device"]) if df["device"].startswith("/dev/") else None
    persistent = df["fs"] not in EPHEMERAL_FS and disk is not None
    return {"hostname": h["hostname"], "zone": h.get("zone"), "region": _region(h["zone"]) if h.get("zone") else None,
            "db": h["db"], "member": h["member"], "os": osr.get("PRETTY_NAME"), "kernel": h["unameR"].strip(),
            "virtualization": VIRT.get((h.get("virt") or "").strip()), "dataPath": h["dataPath"],
            "dataDevice": df["device"], "dataFs": df["fs"], "dataSizeBytes": df["sizeBytes"],
            "dataUsedPct": df["usedPct"], "persistent": persistent, "rotational": bool(disk and disk["rota"])}


def exchange(raw: bytes, case: str) -> Exchange:
    doc = json.loads(raw)
    normalized, rejected = [], []
    for h in doc["hosts"]:
        rec = normalize(h)
        normalized.append(rec)
        if not rec["zone"]:
            rejected.append({"host": rec["hostname"], "reason": "no zone label: placement cannot be checked"})
    normalized.sort(key=lambda r: r["hostname"])
    placed = [r for r in normalized if r["zone"]]
    members: dict[str, list[dict]] = {}
    for r in normalized:
        members.setdefault(r["db"], []).append(r)
    shared, at_risk = [], []
    for db, ms in sorted(members.items()):
        zones: dict[str, list[str]] = {}
        for m in ms:
            if m["zone"]:
                zones.setdefault(m["zone"], []).append(m["hostname"])
        for z, hs in sorted(zones.items()):
            if len(hs) > 1:
                shared.append({"db": db, "zone": z, "hosts": sorted(hs)})
            if (len(ms) - len(hs)) * 2 <= len(ms):
                at_risk.append({"db": db, "zone": z, "membersLost": len(hs), "members": len(ms)})
    eff = Effect()
    at = max(h["collectedAt"] for h in doc["hosts"])
    env = {"source": SOURCE, "version": 1, "observedAt": at, "effectiveFrom": at, "run": RUN}
    for z in sorted({r["zone"] for r in placed}):
        eff.nodes.append(node("Zone", {"tenant": TENANT, "id": f"T01-{z}"}, name=z, region=_region(z), sourceId=z,
                              **env))
    for db in sorted({r["db"] for r in placed}):
        eff.nodes.append(node("Application", {"tenant": TENANT, "id": f"T01-{db}"}, name=db, sourceId=db, **env))
    for r in placed:
        cls = "ephemeral" if not r["persistent"] else ("hdd" if r["rotational"] else "ssd")
        eff.nodes.append(node("Host", {"tenant": TENANT, "id": r["hostname"]}, hostname=r["hostname"], os=r["os"],
                              kernel=r["kernel"], virtualization=r["virtualization"],
                              storageClass=f"{r['dataFs']}/{cls}", sourceId=r["hostname"], **env))
        eff.rels.append(rel("IN_ZONE", ("Host", {"tenant": TENANT, "id": r["hostname"]}),
                            ("Zone", {"tenant": TENANT, "id": f"T01-{r['zone']}"}),
                            {"tenant": TENANT, "source": SOURCE, "sourceId": f"{r['hostname']}@{r['zone']}",
                             "version": 1}, observedAt=at, effectiveFrom=at, run=RUN))
        eff.rels.append(rel("RUNS_ON", ("Application", {"tenant": TENANT, "id": f"T01-{r['db']}"}),
                            ("Host", {"tenant": TENANT, "id": r["hostname"]}),
                            {"tenant": TENANT, "source": SOURCE, "sourceId": f"{r['db']}/{r['member']}",
                             "version": 1}, observedAt=at, effectiveFrom=at, run=RUN))
    eff.nodes.sort(key=lambda n: (n["label"], n["key"]["id"]))
    eff.rels.sort(key=lambda r: (r["type"], r["key"]["sourceId"]))
    outcome = {"hosts": len(normalized), "placed": len(placed), "rejected": rejected,
               "sharedFailureDomains": shared, "quorumAtRisk": at_risk,
               "nonPersistentData": sorted(r["hostname"] for r in normalized if not r["persistent"])}
    return Exchange(normalized=normalized, effect=eff, outcome=outcome)


# ---------------- live: Debian containers ----------------
COLLECT = ("cat /etc/os-release; echo '@@'; uname -r; echo '@@'; lsblk -J -b -o NAME,SIZE,TYPE,ROTA; echo '@@'; "
           "df -PT /data; echo '@@'; cat /etc/hostname; echo '@@'; echo \"$ZONE|$DB|$MEMBER\"; echo '@@'; "
           "cat /etc/debian_version")


def live_check(env) -> LiveResult:
    fixture = json.loads((HERE / "fixtures/happy.inventory.json").read_text())
    hosts, version = [], None
    for i, _ in enumerate(fixture["hosts"], 1):
        osr, uname, lsblk, df, hostname, labels, version = env.exec(f"h{i}", "sh", "-c", COLLECT).split("@@\n")
        zone, db, member = labels.strip().split("|")
        hosts.append({"hostname": hostname.strip(), "zone": zone or None, "db": db, "member": member,
                      "collectedAt": fixture["hosts"][0]["collectedAt"], "virt": None, "dataPath": "/data",
                      "osRelease": osr, "unameR": uname, "lsblk": json.loads(lsblk), "df": df})
    ex = exchange(json.dumps({"hosts": hosts}).encode(), "happy")
    return LiveResult(version=version.strip(), exchange=ex,
                      detail={"kernel": hosts[0]["unameR"].strip(), "dataDevice": ex.normalized[0]["dataDevice"],
                              "dataFs": ex.normalized[0]["dataFs"]})


CONTRACT = Contract(
    id="T01",
    source_format="Host inventory JSON assembled from /etc/os-release, uname -r, lsblk -J, df -PT and "
                  "systemd-detect-virt output plus the collector's zone/db/member labels",
    ontology="operations",
    cases=[Case("happy", "fixtures/happy.inventory.json",
                "Five hosts: graph-prod's three primaries sit in three zones (it survives a zone loss); "
                "graph-analytics' two secondaries share eu-west-1a, the replicas sharing a failure domain that the "
                "README's design question asks for, and that database loses every member if that zone fails."),
           Case("edge", "fixtures/edge.inventory.json",
                "README acceptance (disk and restore on the real storage class), the part a fixture shows: T01-H6's "
                "/data is tmpfs (not persistent), T01-H8's data disk is rotational on bare metal, T01-H7 has no zone "
                "label and is rejected, and two members share eu-west-1b. Disk latency and restore time on the real "
                "storage class need the production hosts and remain to be measured there.")],
    exchange=exchange,
    live=Live(kind="service", version="13.8", check=live_check, compose="live/compose.yml", compare="outcome",
              note="debian:13.8-slim x5: os-release, uname, lsblk -J, df -PT from real containers; compared on the "
                   "outcome because kernels and disks are the Docker VM's"),
    activation="Run the collector (the same five commands) on each database host from the configuration "
               "management agent and label each record with the host's zone, database and member name from the "
               "CMDB or cloud metadata; send the records as one inventory document.",
    upstream="Debian 13.8 (trixie); util-linux lsblk JSON output; coreutils df -P",
    license="GPL-2.0 (Linux kernel); distribution packages under their own licences",
)
