"""T19 Redis / Valkey: cached graph features with age, dependency fan-out and permission-driven bypass (README T19).

Source: the commands a feature publisher sends to Valkey, in valkey-cli / redis-cli input syntax (one command per line,
shell-style quoting):
  SET cf:feat:<tenant>:<entity>:<model> '<JSON entity,version,asOf,score,ttl,dependsOn>' EX <ttl>
  XADD cf:invalidations <ms>-<seq> entity <id> reason <graph-change|permission-revoked> at <ISO instant>
Change events and permission revocations are kept in a stream (not PUBLISH) so a late reader still sees them.

Normalized: one record per cached feature: entity, version, asOf, score, ttl, fanOut (number of graph entities the
feature depends on).
Effect: none (the cache serves the scoring path; it never writes the graph).
Outcome, evaluated at the latest instant in the input: which keys an invalidation removes (the changed entity and
every feature depending on it: the dependency fan-out), which entities must bypass the cache because a permission was
revoked, which entries are stale (age over their ttl), and the age of every entry still served.

Edge (README acceptance: "Track feature age and dependency fan-out. Bypass cache for revoked permissions"): a feature
older than its ttl is reported stale and not served; a feature that depends on five entities reports fan-out 5; a
permission revocation forces a bypass for that entity even though its cache entry is fresh.

Live (service): valkey/valkey:8.1.4. The happy commands go through valkey-cli inside the container; the check reads the
keys back (SCAN, GET, PTTL) and the stream (XRANGE), rebuilds the same command text from what the server holds, and
runs the adapter on it.
"""

from __future__ import annotations

import json
import shlex
from datetime import datetime
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
STREAM = "cf:invalidations"


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s)


def parse(raw: bytes) -> tuple[list[dict], list[dict]]:
    feats, events = [], []
    for line in raw.decode().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        argv = shlex.split(line)
        cmd = argv[0].upper()
        if cmd == "SET":
            key, val = argv[1], json.loads(argv[2])
            opts = [a.upper() for a in argv[3:]]
            ex = int(argv[3 + opts.index("EX") + 1]) if "EX" in opts else None
            if ex != val["ttl"]:
                raise ValueError(f"{key}: EX {ex} differs from the payload ttl {val['ttl']}")
            feats.append({"key": key, **val})
        elif cmd == "XADD" and argv[1] == STREAM:
            f = dict(zip(argv[3::2], argv[4::2], strict=True))
            events.append({"id": argv[2], "entity": f["entity"], "reason": f["reason"], "at": f["at"]})
        else:
            raise ValueError(f"unexpected command: {line[:80]}")
    return feats, events


def exchange(raw: bytes, case: str) -> Exchange:
    feats, events = parse(raw)
    now = max([f["asOf"] for f in feats] + [e["at"] for e in events], key=_t)
    revoked = sorted({e["entity"] for e in events if e["reason"] == "permission-revoked"})
    changed = sorted({e["entity"] for e in events if e["reason"] == "graph-change"})
    invalidated = sorted(f["key"] for f in feats if any(c == f["entity"] or c in f["dependsOn"] for c in changed))
    fan = {c: sorted(f["entity"] for f in feats if c == f["entity"] or c in f["dependsOn"]) for c in changed}
    stale, served, bypass = [], [], []
    for f in sorted(feats, key=lambda x: x["key"]):
        age = int((_t(now) - _t(f["asOf"])).total_seconds())
        if f["entity"] in revoked:
            bypass.append(f["key"])
        elif f["key"] in invalidated:
            continue
        elif age > f["ttl"]:
            stale.append({"key": f["key"], "ageSeconds": age, "ttl": f["ttl"]})
        else:
            served.append({"key": f["key"], "ageSeconds": age})
    normalized = sorted(({"entity": f["entity"], "version": f["version"], "asOf": f["asOf"], "score": f["score"],
                          "ttl": f["ttl"], "fanOut": len(f["dependsOn"])} for f in feats),
                        key=lambda r: (r["entity"], r["version"]))
    outcome = {"evaluatedAt": now, "entries": len(feats), "served": served, "stale": stale, "bypass": bypass,
               "invalidated": invalidated, "invalidationFanOut": fan,
               "maxFanOut": max((len(f["dependsOn"]) for f in feats), default=0)}
    return Exchange(normalized=normalized, effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    raw = (HERE / "fixtures/happy.valkey.txt").read_text()
    lines = [x for x in raw.splitlines() if x.strip() and not x.lstrip().startswith("#")]
    env.exec("valkey", "valkey-cli", stdin="\n".join(lines) + "\n")
    keys = sorted(env.exec("valkey", "valkey-cli", "--scan", "--pattern", "cf:feat:*").split())
    rebuilt, ttls = [], {}
    for k in keys:
        val = env.exec("valkey", "valkey-cli", "GET", k).rstrip("\n")
        pttl = int(env.exec("valkey", "valkey-cli", "PTTL", k).strip())
        ttl = json.loads(val)["ttl"]
        if not 0 < pttl <= ttl * 1000:
            raise RuntimeError(f"{k}: server PTTL {pttl} ms does not match the written ttl {ttl}s")
        ttls[k] = pttl
        rebuilt.append(f"SET {k} {shlex.quote(val)} EX {ttl}")
    out = env.exec("valkey", "valkey-cli", "--json", "XRANGE", STREAM, "-", "+")
    entries = json.loads(out)
    for sid, fields in entries:
        rebuilt.append(f"XADD {STREAM} {sid} " + " ".join(shlex.quote(x) for x in fields))
    info = env.exec("valkey", "valkey-cli", "INFO", "server")
    version = next(x.split(":", 1)[1].strip() for x in info.splitlines() if x.startswith("valkey_version:"))
    return LiveResult(version=version, exchange=exchange(("\n".join(rebuilt) + "\n").encode(), "happy"),
                      detail={"keys": len(keys), "pttlMs": ttls, "streamEntries": len(entries)})


CONTRACT = Contract(
    id="T19",
    source_format="valkey-cli command input (RESP commands SET … EX and XADD), JSON cache values",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.valkey.txt",
                "Three cached model-m3 features and one graph change event: the change to T19-A1 invalidates the two "
                "features that depend on it (fan-out 2); the third is served with its age."),
           Case("edge", "fixtures/edge.valkey.txt",
                "README acceptance: feature age, dependency fan-out and bypass for revoked permissions. T19-E11 is "
                "300 s old with a 60 s ttl and is reported stale; T19-E12 depends on five entities (fan-out 5); a "
                "permission revocation for T19-E13 forces a bypass although its entry is fresh. Wiring the "
                "invalidation stream to Neo4j CDC (README reference) is not exercised.")],
    exchange=exchange,
    live=Live(kind="service", version="8.1.4", check=live_check, compose="live/compose.yml",
              note="valkey/valkey:8.1.4; commands through valkey-cli, read back with SCAN/GET/PTTL/XRANGE"),
    activation="Point the feature publisher at Valkey with these key and stream names; run the adapter on a dump of "
               "the keyspace (SCAN/GET) and the cf:invalidations stream, or call exchange() in the scoring service "
               "before serving a cached feature.",
    upstream="Valkey 8.1.4 (Redis-compatible RESP)",
    license="BSD-3-Clause",
)
