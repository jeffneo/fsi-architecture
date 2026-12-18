"""The full seed path for one run, in dependency order (used by `make seed` and the golden tests).

1. generate the fixture tables            (seed.generate)
2. migrate constraints from the ontology   (graph.migrate)
3. file-fed nodes                          (graph.load, phase nodes)
4. architecture B system of record                (T07: write PostgreSQL, consistent snapshot + watermark -> sink)
5. architecture C holdings                        (T24: local apply, or Parquet + Iceberg + Spark connector -> sink)
6. file-fed relationships                  (graph.load, phase relationships)
7. architecture A event streams                   (T05 local replay -> sink, alert candidates; events.jsonl)
8. architecture E index                           (T69: embed chunks with the configured embedder, offline by default)

Usage: python -m seed.pipeline --run demo42 [--seed 42] [--scale tiny] [--fixtures tiny,e-research,f-pricing,g-ontology]
                               [--stream local|kafka] [--holdings local|spark]
       python -m seed.pipeline --run std42 --scale standard [--multiplier 0.1]   (architecture D history: seed_history)
"""

from __future__ import annotations

import argparse
import sys

from adapters.T05_kafka import replay
from adapters.T07_postgresql import sync
from adapters.T24_iceberg import holdings as holdings_feed
from adapters.T77_trino import federation
from adapters.T80_openfga import fga
from graph import load as loader
from graph.connection import UnsafeTarget
from graph.load import LoadError, read_run
from graph.migrate import migrate
from jobs.e_rag import index as rag_index
from jobs.f_impact import valuation
from seed import generate


def seed_history(run: str, seed: int, scale: str, multiplier: float, say) -> dict:
    """Standard or large history for architecture D: generated, then bulk-loaded through the same ontology mappings in
    chunked transactions (no PostgreSQL bootstrap, event replay or alert worker: this run is model data)."""
    man = generate.generate(run, seed, scale, (), multiplier=multiplier)
    say(f"generate: run {run} scale {scale} x{multiplier}: {sum(man['rows'].values())} rows, "
        f"sha256 {man['combinedSha256'][:16]}; truth kept apart in seed/out/{run}/truth/")
    migrate()
    nodes = loader.load(run, "nodes", include_feeds=True, chunk=10_000)
    rels = loader.load(run, "relationships", include_feeds=True, chunk=10_000)
    say(f"load (bulk): {nodes['nodesWritten']} nodes, {rels['relationshipsWritten']} relationships")
    return {"manifest": man, "nodes": nodes, "relationships": rels}


def seed_run(run: str, seed: int = 42, scale: str = "tiny",
             fixtures: tuple[str, ...] = generate.DEFAULT_FIXTURES, quiet: bool = False, stream: str = "local",
             holdings: str = "local", spark=None, multiplier: float = 1.0) -> dict:
    """stream: local (deterministic file replay) or kafka (publish to Kafka; the Neo4j sink connector writes).
    holdings: local (apply the holdings rows directly) or spark (Parquet + Iceberg, Spark writes via the connector)."""
    if stream not in ("local", "kafka"):
        raise ValueError(f"stream {stream!r} must be local or kafka")
    if holdings not in ("local", "spark"):
        raise ValueError(f"holdings {holdings!r} must be local or spark")
    say = (lambda *_: None) if quiet else print
    if scale != "tiny":
        return seed_history(run, seed, scale, multiplier, say)
    man = generate.generate(run, seed, scale, fixtures)
    say(f"generate: run {run} {sum(man['rows'].values())} rows, sha256 {man['combinedSha256'][:16]}")
    migrate()
    nodes = loader.load(run, "nodes")
    say(f"load nodes: {nodes['nodesWritten']}")
    sync.seed_source(run)
    boot = sync.bootstrap(run)
    say(f"T07 bootstrap: {boot['accepted']} accepted, {boot['duplicate']} duplicate, watermark {boot['watermark']}, "
        f"matches fixture {boot['matchesFixture']}, review candidates {len(boot['reviewCandidates'])}")
    if holdings == "spark":
        from adapters.T24_iceberg import lake  # optional dependency: uv sync --extra spark
        hold = lake.publish_and_load(run, spark)
        say(f"T24 lake: Iceberg snapshots {hold['icebergSnapshots']}; Spark wrote {hold['written']}, "
            f"graph has {hold['graphCounts']}, parked {hold['parked']}")
    else:
        hold = holdings_feed.apply(run)
        say(f"T24 holdings (local): {hold['accepted']} accepted, {hold['duplicate']} duplicate")
    fed = federation.apply_local(run)
    say(f"T77 federation feed (local): {fed['accepted']} accepted, {fed['duplicate']} duplicate"
        " (make federate reads the same rows through Trino)")
    rels = loader.load(run, "relationships")
    say(f"load relationships: {rels['relationshipsWritten']}")
    ents = fga.apply(run)
    say("T80 OpenFGA: " + "; ".join(f"tenant {t}: {r['tuples']} tuples copied under model {r['model']}"
                                    for t, r in ents.items()))
    replay.write_events(run)
    if stream == "kafka":
        rep = _via_kafka(run, say)
    else:
        rep = replay.replay(run, replay.run_events(run))
        p = rep["passes"][0]
        say(f"T05 replay: {rep['events']} events, accepted {p['accepted']}, duplicate {p['duplicate']}, "
            f"rejected {p['rejected']}, pending {p['pendingRetry']}; alerts opened {rep['alerts']['opened']}")
        if rep["rejected"] or rep["pending"]:
            raise LoadError(f"replay left rejected/pending events: {rep['rejected'] or rep['pending']}")
    idx = rag_index.index(run)
    say(f"E index: {idx['embedded']} chunks embedded with {idx['embedder']} (offline unless CF_EMBEDDER says otherwise)")
    incidents = {}
    for tenant, price in corrected_prices(run):
        v = valuation.run(run, tenant, price)
        incidents[f"{tenant}:{price}"] = v
        say(f"F valuation: {price} v{v['bad']['version']} -> v{v['good']['version']}, {v['currency']} "
            f"{v['overstatementMinor']} minor units over {len(v['portfolios'])} portfolios and "
            f"{len(v['clientAccounts'])} client accounts")
    return {"manifest": man, "nodes": nodes, "bootstrap": boot, "holdings": hold, "federation": fed,
            "relationships": rels,
            "entitlements": ents, "replay": rep, "index": idx, "incidents": incidents}


def corrected_prices(run: str) -> list[tuple[str, str]]:
    """(tenant, priceId) of every price in the run with a correcting version: each is a architecture F incident."""
    _, rows = read_run(run)
    return sorted({(r["tenant"], r["id"]) for r in rows.get("prices", []) if r.get("prevVersion")})


def _via_kafka(run: str, say) -> dict:
    from adapters.T05_kafka import kafka  # optional dependency: uv sync --extra kafka

    if kafka.status()["connector"] != "RUNNING":
        kafka.setup()
    n = kafka.publish(kafka.run_events(run))
    lag = kafka.wait_for_sink()
    issues = kafka.drain(run=run)
    alerts = kafka.alerts(run=run)
    say(f"T05 Kafka: published {n}, sink lag {lag}, re-published {issues['republished']} resolved "
        f"{issues['resolved']} quarantined {issues['quarantined']}; alert decisions {alerts['decisions']}, "
        f"opened {alerts['opened']}")
    if issues["quarantined"]:
        raise LoadError(f"Kafka path quarantined events: {issues}")
    return {"published": n, "lag": lag, "sinkIssues": issues, "alerts": alerts}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--scale", default="tiny")
    ap.add_argument("--fixtures", default=",".join(generate.DEFAULT_FIXTURES))
    ap.add_argument("--stream", default="local", choices=["local", "kafka"])
    ap.add_argument("--holdings", default="local", choices=["local", "spark"])
    ap.add_argument("--multiplier", type=float, default=1.0)
    a = ap.parse_args(argv)
    try:
        seed_run(a.run, a.seed, a.scale, tuple(x for x in a.fixtures.split(",") if x), stream=a.stream,
                 holdings=a.holdings, multiplier=a.multiplier)
    except NotImplementedError as e:
        print(f"seed: {e}", file=sys.stderr)
        return 2
    except (LoadError, UnsafeTarget, ValueError) as e:
        print(f"seed: FAILED: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
