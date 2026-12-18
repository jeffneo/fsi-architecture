# Development plan · Connected Finance

Working plan for building the README specification. The README is the contract; this file sequences the work. Milestones follow the README's release gates (M0–M8). Build order is **B → A → C → D → E → F → G**; every step leaves `make up` and the earlier scenes working.

## Working principles

Taken from the field guide (`Neo4j-Financial-Services.html`) that preceded the README. They apply to every phase.

1. **One decision, one team per scene.** Each scene is a hypothesis to test with a buyer, not a claim. Name the decision it changes.
2. **Baseline beside every graph result.** Each phase ships the incumbent method (recursive SQL, direct lookup, hierarchy join, manual change) alongside the graph result, with the same inputs and cutoffs. If the baseline matches at lower cost, report that and stop.
3. **Use the graph only where it fits.** Fixed joins stay in SQL, time-window counts in Flink, full scans and aggregation in Spark, and numbers (valuations, exposure totals, model scores) in deterministic jobs. The graph supplies relationships, paths and evidence.
4. **Bounded, scoped, deterministic queries.** Tenant from auth context, explicit hop and result limits, stable ordering. A result cap limits display, not traversal cost, so profile the highest-degree nodes.
5. **Positive, near miss, out-of-time, restricted.** Every scene's fixture has all four before the query is written.
6. **Permissions apply to everything shown.** That includes intermediary nodes, counts, derived answers and exports, not only endpoints.

## Status

| Item | State |
| --- | --- |
| Neo4j Enterprise 2026.11.0, GDS Enterprise 2026.11.0 (licensed), APOC core | Running, `deploy/docker-compose.yml` |
| Neo4j Enterprise Studio 2026.12.11 with `tools-storage` asset store | Running at http://localhost:8080 |
| Generated local secrets (`deploy/.env`), loopback-only ports | Done via `make env` / `make up` |
| Phase 0 · Foundations (M0) | Done 2026-12-17: `make doctor && make validate-ontology && make seed && make test-golden` pass locally (62 tests, 7 scene tests skipped until their phases). Not committed; CI workflow written but not yet run on a remote. |
| Phase 1 · B then A (M1) | Built and committed 2026-12-17; CI fixes for the dev token secret length and the Studio-only `tools-storage` database followed. Local profile: PostgreSQL + gateway; flagship profile adds Kafka + Connect. See the Phase 1 section for what was built and the deviations. |
| Phase 2 · C (M2) | Built 2026-12-17, not committed. Local profile applies holdings directly; flagship adds Spark 4.1 + Iceberg 1.12 + the Neo4j Spark connector. See the Phase 2 section. |
| Phases 3–8 | Unbuilt |

## Phase 0 · Foundations (→ M0 · Contracts) · done

What exists: `docs/adr/000–004`, `contracts/ontology/connected-finance.yaml` (20 node types, 29 relationship types, 31 seed tables, 871 generated constraints/indexes), JSON Schemas, Avro placeholder, B DDL (unexecuted until PostgreSQL arrives), access matrix, `seed/` fixtures + generator + committed checksums + answer keys, `graph/` (ontology, migrate, load, reset, doctor), `adapters/manifest.yaml` (83 records: 80 unbuilt, T71 and T81 configured, T78 blocked), `tests/` (unit, oracle-checked answer keys, live-graph golden tests), CI and pre-commit config.

Original task list:

Goal: a repo a coding assistant can extend safely, with exact golden answers before any query exists.

1. **Skeleton**: `contracts/ seed/ graph/ adapters/ jobs/ services/ console/ deploy/ tests/ evidence/`. `git init`, pre-commit, CI on every push.
2. **ADRs**: ADR-000 ontology-first graph model (Neo4j Ontology Graph Spec document is the source for constraints, import mappings and canonical queries; Ossie is the exchange format at the edges); ADR-001 hosting and profiles (Compose locally, Helm later); ADR-002 temporal identity (tenant + source + sourceId + version, as-of semantics, retractions); ADR-003 language split (Java/Spring Boot gateway, Python for seed, jobs, models and retrieval, React/TypeScript console); ADR-004 authorization (gateway-derived tenant and purpose; OpenFGA as the decision point for F).
3. **Graph ontology document**: `contracts/ontology/connected-finance.yaml` in the Neo4j Ontology Graph Spec format, pinned schema version (3.0.0 today). Covers the A–F graph contract. CI validates it with the JSON Schema plus a reference-rule check; constraints and migrations are generated from it; canonical read queries live in its `tools`. `make validate-ontology`.
4. **Adapter manifest**: `adapters/manifest.yaml`, one record per T01–T83 with the README's fields and status `unbuilt`. A schema test and a generator for the console's integration inventory.
5. **Contracts**: JSON Schema for the record envelope and each tiny fixture file; Avro placeholders for `payments.v1`; SQL DDL for the B tables (`party, account, account_holder, ownership, outbox`).
6. **Seed generator** (`seed/`, Python): tiny golden fixture exactly as written, the B correction fixture, the F pricing incident fixture, the G ontology fixture (v1/v2 control definitions), tenant X decoy, future case for A1. Deterministic by seed, checksums published.
7. **Answer keys**: machine-readable expected results for every scene (48% indirect, 20%/50% group, 20% verified after correction, USD 25,000,000 incident split, authorized advisers U1/U2, G: 20% vs 50% on June 3, both 50% on June 1).
8. **Graph migrations** (`graph/`): composite uniqueness constraints on (tenant, id) per label generated from the ontology document, idempotent migration runner, rebuild and scoped reset by run ID.
9. **Make targets**: `doctor`, `validate-ontology`, `seed`, `test-golden`, `reset RUN=…`, extending the existing `up/down/status`.

Exit: `make up && make validate-ontology && make seed SEED=42 SCALE=tiny && make test-golden` passes against the real local Neo4j; reset touches only `run=demo42`.

## Phase 1 · B then A (→ M1) · built

What exists:
- **Contract.** Ontology v0.2.0 (23 node types, 32 relationship types, 12 canonical tools): AlertCandidate, SourceWatermark, SinkIssue, payment SUPERSEDES, ABOUT and CITES. `contracts/feeds.yaml` routes each table to a feed: postgres-b (T07), or payments, devices and adjudications (T05); everything else loads from files. `graph/contract.py` generates `graph/generated/sink.json` (one statement per feed table, plus a topic form for the connector) and `tools.json`. The local poller, local replay, gateway replay and Kafka connector all run these same statements (`make contracts`, `make contracts-check`).
- **B.** `adapters/T07_postgresql/sync.py` covers seed-source, a REPEATABLE READ snapshot and watermark bootstrap (rows hash-compared with the fixture), outbox apply after the watermark, the correction fixture, and duplicate-name review. The recursive SQL baseline is in `baseline.sql`. Tool `ownership_paths` uses a quantified path pattern with ≤6 hops, current-as-of per hop, and circular and truncated flags. `services/ownership/control.py` produces interest, verified control paths, and disputed and unverified links. `tests/golden/test_scene_b.py` covers correction, cycle, truncation, duplicate name, deleted link, out-of-order and padding.
- **A.** `adapters/T05_kafka/replay.py` runs the local stream path. `kafka.py` covers the flagship path: topics, the connector, publish, drain and the alert worker. `services/alerts/evaluate.py` puts the direct lookup beside the two-hop device expansion, with hubs excluded before expansion and future cases excluded. `tests/golden/test_scene_a.py` and `tests/golden/test_kafka.py` cover redelivery plus connector restart (1 transfer, 1 candidate), reversal, tenant X, malformed events parked, missing endpoints retried, and Kafka graph equal to local graph.
- **Gateway.** `services/gateway` is Spring Boot 4.2.1 on Java 21. It runs only the ontology tools, checks labels per persona from the access matrix, and takes tenant and purpose from a signed dev token stub (`make token`). Endpoints are `GET /cases/{id}/network`, `GET /parties/{id}/control` and `POST /demo/replay` (local only). `tests/golden/test_gateway.py` checks parity with the Python answers.
- **Demo.** `make demo SCENE=A|B` prints the question, the baseline answer and the graph answer.
- **Evidence.** `evidence/benchmarks/a-kafka-event-to-visible.json`, measured on one laptop with one event in flight: p50 72 ms, p95 81 ms, p99 196 ms.

Deviations from the task list below:
- **Problem events park as `SinkIssue` nodes instead of going to a DLQ topic.** Neo4j Kafka connector 6.1.0 fails the sink task on any Cypher error, even with `errors.tolerance=all`, so a statement that throws stops the feed. The generated statements return their problems instead of throwing. Events missing an endpoint park as `retry`, and `kafka drain` re-publishes them up to 5 attempts. Invalid events and run clashes park as `quarantined`. The DLQ topic still catches converter errors such as malformed JSON.
- **Outbox changes are applied by a local poller, not relayed through Kafka.** The `registry.v1` topic statement exists, but the Debezium or relay leg is not built.
- **Two items are deferred:** ER merge history (needs C's resolution step) and the Oracle and Db2 read-only follow-ups.
- **The two-hop profile ran at tiny scale only.** p95/p99 at standard scale on the highest-degree devices is still open.

Original task list:

**B · Ownership** (first, because A and C depend on the party graph)
- Add PostgreSQL to Compose. Snapshot + watermark bootstrap, then outbox-driven changes by source version.
- Bounded ownership traversal (≤6 hops, cycle detection, truncation flags) with evidence IDs; recursive SQL baseline beside it.
- Tests: correction replay, duplicate name, cycle, deleted link. `GET /parties/CO/control`.
- Entity resolution keeps a merge history so a false merge can be split later without losing evidence.
- Oracle (Free container) and Db2 (Community container) adapters as read-only follow-ups; hash-compare outputs.

**A · Connected payment**
- Add Kafka (KRaft) + Kafka Connect with the Neo4j sink connector. Topics `payments.v1`, devices, adjudications, outgoing alerts.
- Idempotent upserts keyed by event key, version ordering, DLQ for malformed records, retry queue for missing endpoints.
- Two-hop device expansion with hub exclusion and cutoff checks vs direct lookup. `POST /demo/replay`, `GET /cases/P7/network`.
- Tests: E7 replayed twice + consumer restart = one transfer, one candidate; reversal preserves evidence; tenant X D9 never joins.
- Profile the two-hop expansion on the highest-degree devices at standard scale; record p95/p99.

**Gateway**: Spring Boot case gateway that only runs canonical queries declared in the ontology document; tenant/purpose from auth context. Keycloak can wait — use a signed dev token stub labeled as such.

## Phase 2 · C (→ M2) · built

What exists:
- **Contract.** Ontology v0.3.0 (14 tools). `exposure_snapshot` returns the valued holdings snapshot published by asOf, with a stale flag when a newer one exists. `position_group_assignments` gives one verified ultimate group per position (≤6 hops); its statuses are resolved, standalone, conflict, circular, truncated and missing-issuer, with alternate paths, a disputed group and evidence. Snapshot nodes carry `tableName` and `tableSnapshotId`. `contracts/feeds.yaml` adds the `holdings` feed (transport lake), so portfolios, snapshots, securities and positions are written by the shared statements, not the file loader.
- **Lake path (flagship, `--holdings spark`).** `adapters/T24_iceberg/lake.py` writes the holdings tables as Parquet and registers them as Iceberg tables in a local Hadoop catalog (`seed/out/lake`). It records each table's Iceberg snapshot ID, reads each table back pinned with `versionAsOf`, and writes through the Neo4j Spark connector, nodes first, with conflicting writes partitioned together. It then reconciles rows written against the connector's read-back counts and parked SinkIssues. The local path (`adapters/T24_iceberg/holdings.py`) applies the same rows through the same statements. A test proves both build the same graph.
- **Answer.** `services/exposure` (Python), `Exposure.java` (gateway, `GET /portfolios/{id}/exposure?asOf=&snapshot=`, persona portfolio_risk) and `jobs/c_exposure/job.py` (Spark, `DecimalType(38,0)`) compute the same figures; golden tests hold them equal:
  - direct issuer totals, verified group totals, disputed value, unknown weight (in the denominator) and the review queue
  - the 40% limit breaches and position-level reconciliation
- **Baselines.** Direct issuer aggregation, and the customer's one-level hierarchy join (current majority owner). The join runs as SQL over PostgreSQL (`hierarchy_join.sql`) and in Spark over JDBC. Both leave Atlas at 20% on June 1, while the verified graph assignment gives 50% and breaches the limit.
- **Export.** Explainable rows go to Parquet and to an Iceberg table. Columns: positionId, groupId, snapshotId, tableSnapshotId, graphVersion, pathIds, valueMinor, currency, status, disputedGroupId, asOf.
- **Fixtures and tests.** `seed/fixtures/c-adverse` (tenant T) covers a duplicate path, a conflict between two verified controllers, a missing issuer, a cycle, and a newer snapshot that makes HT1 stale; a snapshot published after asOf is invisible. Tests are `tests/golden/test_scene_c.py` (local), `test_lake.py` (Spark; skipped without the spark extra or a JVM) and the C cases in `test_gateway.py`. `make demo SCENE=C`, `make exposure-job`, and `make seed PROFILE=flagship` (Kafka and Spark) run it.

Deviations and notes:
- **Governed reads through the connector use `script` plus `apoc.cypher.run`.** The connector's `query` option takes no parameter map. The job's `script` returns the checked parameters as a map, available to the query as `scriptResult`. The canonical tool's Cypher then runs unchanged inside `apoc.cypher.run` with that map bound (`lake.tool_read`). Rows come back as JSON against a fixed schema, so column types don't depend on sampling. The query is guarded with `IS NOT NULL` because the connector samples it for a schema before the script result exists. Reads use one partition and no retries. Golden tests hold the connector reads equal to the driver reads (demo42 and `c-adverse`) and check that quotes in a parameter stay data. Writes still go through `apoc.cypher.doIt`. Count checks use label reads with pushed-down filters, since an ownership walk can't be pushed down as a filter.
- **Connector writes run inside `apoc.cypher.doIt`.** Connector 6.x parses and re-renders write queries and breaks constructs the generated statements use. As with the Kafka connector, each statement runs unchanged inside `apoc.cypher.doIt`.
- **Version choice.** Iceberg publishes Spark runtimes only up to 4.1, so the lake path uses PySpark 4.1.4 with connector 6.1.2 (the build the compatibility table maps to Spark 4.1). Spark resolves jars from Maven Central only, through `deploy/lake/ivysettings.xml`, because `~/.m2` can hold POMs without jars.
- **Databricks (T74) stays `blocked` without a workspace.** The job uses only Spark 4.1 APIs.
- **No standard-scale timing yet.** Per-refresh time is in `evidence/runs/<run>/c-*.json`; tiny scale only.

Original task list:

- Local Spark + Iceberg (REST catalog or Hadoop catalog on a volume). H1 as Parquet → Iceberg, snapshot ID recorded.
- Neo4j Spark connector: nodes then relationships; read back one approved group per position; decimal aggregation; count once across alternate paths; unresolved stays in the denominator.
- `GET /portfolios/FUND1/exposure`; Parquet export of explainable rows. Tests: duplicate path, missing issuer, stale H1.
- Databricks job is optional and stays `blocked` without a workspace.

## Phase 3 · D (→ M3)

- Standard-scale generator (10k accounts, 100k transfers, 180 days) with truth in a separate store.
- Point-in-time feature table; GDS WCC on historical projections only; edge_index export with immutable ID map.
- XGBoost baseline vs graph features at equal tuning budget; PyTorch classifier; day-level bootstrap intervals; top-1% per day ranking. `GET /models/compare`.
- Leakage tests: future links, post-decision labels, generator metadata.

## Phase 4 · E (→ M4)

- Chunking with offsets and hashes; assertion → chunk links; neo4j-graphrag with a configurable embedder plus a labeled offline extractive mode.
- Filter before retrieval and before render; research persona cannot see F3, accounts or case counts.
- 30-question suite (10 direct, 10 multi-hop, 5 unanswerable, 5 denied) and prompt-injection fixtures. `POST /research/ask`. Any disclosure fails the build.

## Phase 5 · F (→ M5)

- Add Trino (catalogs: PostgreSQL, Iceberg/Parquet), DataHub (quickstart profile; heavy, run on demand) and OpenFGA (with Postgres store) to the `flagship` profile.
- T77: federated holdings query → selected relationships in Neo4j with source catalog and effective dates; reconcile to sources.
- T79: import datasets, fields, data jobs, dashboards and owners via GraphQL/MCEs; report lineage coverage gaps.
- T80: sync tuples and model IDs; graph proposes entitlement paths, OpenFGA Check confirms; delegation, team membership and revocation tests.
- Compute the valuation delta in a deterministic job (Python or Spark), not in Cypher; the graph traces where it lands.
- `GET /incidents/PX7/impact` returning the exact answer key; baseline = separate federated query + catalog search + entitlement checks, timed.
- T78 Denodo stays `blocked` until a licensed instance exists.

## Phase 6 · G (→ M6)

- Author the control and group-exposure concepts as an Apache Ossie ontology, a mapping document to the holdings/ownership datasets and a semantic model with the group exposure metric. Pin the Ossie spec version (incubating; schema still moving).
- T82 bridge: Ossie concepts and mappings → the T81 Neo4j ontology document; round-trip test keeps both in step.
- Load ontology v1 and v2; `GET /ontology/diff` reports changed concepts, canonical queries, metrics and results. Regression test: B, C and E (as of June 3) move; A, D and F do not.
- Export the semantic model through one open-source Ossie converter (candidate: dbt MetricFlow) and compute the metric outside Neo4j; it must equal the graph for both versions.
- Optional T83: import FIBO Business Entities ownership/control concepts via OWL → LinkML → Ossie; record IRIs and list dropped axioms.

## Phase 7 · Presenter experience (→ M7)

- React/TypeScript console: linked tables, path viewer built on the Neo4j Visualization Library (NVL; check its licensing), as-of clock, source drawer, baseline toggle, backend badge on every screen, integration health page.
- Baseline toggle on every scene screen, showing the incumbent result from principle 2.
- `make demo SCENE=A…G`, one-command rehearsal, fault injection (pause ingestion, remove filing), stale banners, recorded fallback with build and date.

## Phase 8 · Extension matrix (→ M8)

- Work the manifest: each T-ID gets a contract test and either `fixture only`, `live verified` or a stated blocker.
- Pick follow-on scenarios with the field team; reuse fixtures, extend the model only when needed.

## Laptop resource budget

Local profile (Neo4j, PostgreSQL, API, UI) should fit in ~6 GB. Flagship services are staged, not all-at-once: Kafka/Connect for A, Spark for C and D, DataHub only for F, the semantic-layer converter only for G. Compose profiles per scene keep this manageable.

## Open decisions

1. Repo hosting and whether to `git init` now.
2. Embedding provider for E (local model vs approved external endpoint).
3. Whether the gateway is Spring Boot only, or Spring Boot + a Python retrieval service behind it (README implies both).
4. Iceberg catalog flavour (REST catalog container vs Hadoop catalog on disk).
5. Owners for each milestone and for the adapter manifest.
6. Which open-source semantic layer receives the Ossie export in G, and whether FIBO alignment (T83) is in scope for the first pass.
7. Who owns the ontology document and approves definition changes (the G story assumes a named approver).
