# Development plan · Connected Finance

Working plan for building the README specification. The README is the contract; this file sequences the work. Milestones follow the README's release gates (M0–M8). Build order is **B → A → C → D → E → F → G**; every step leaves `make up` and the earlier architectures working.

## Working principles

Taken from the field guide (`Neo4j-Financial-Services.html`) that preceded the README. They apply to every phase.

1. **One decision, one team per architecture.** Each architecture is a hypothesis to test with the stakeholder who owns the decision, not a claim. Name the decision it changes.
2. **Baseline beside every graph result.** Each phase ships the incumbent method (recursive SQL, direct lookup, hierarchy join, manual change) alongside the graph result, with the same inputs and cutoffs. If the baseline matches at lower cost, report that and stop.
3. **Use the graph only where it fits.** Fixed joins stay in SQL, time-window counts in Flink, full scans and aggregation in Spark, and numbers (valuations, exposure totals, model scores) in deterministic jobs. The graph supplies relationships, paths and evidence.
4. **Bounded, scoped, deterministic queries.** Tenant from auth context, explicit hop and result limits, stable ordering. A result cap limits display, not traversal cost, so profile the highest-degree nodes.
5. **Positive, near miss, out-of-time, restricted.** Every architecture's fixture has all four before the query is written.
6. **Permissions apply to everything shown.** That includes intermediary nodes, counts, derived answers and exports, not only endpoints.

## Status

| Item | State |
| --- | --- |
| Neo4j Enterprise 2026.11.0, GDS Enterprise 2026.11.0 (licensed), APOC core | Running, `deploy/docker-compose.yml` |
| Neo4j Enterprise Studio 2026.12.11 with `tools-storage` asset store | Running at http://localhost:8080 |
| Generated local secrets (`deploy/.env`), loopback-only ports | Done via `make env` / `make up` |
| Phase 0 · Foundations (M0) | Done 2026-12-17: `make doctor && make validate-ontology && make seed && make test-golden` pass locally (62 tests, 7 architecture tests skipped until their phases). Not committed; CI workflow written but not yet run on a remote. |
| Phase 1 · B then A (M1) | Built and committed 2026-12-17; CI fixes for the dev token secret length and the Studio-only `tools-storage` database followed. Local profile: PostgreSQL + gateway; flagship profile adds Kafka + Connect. See the Phase 1 section for what was built and the deviations. |
| Phase 2 · C (M2) | Built and committed 2026-12-17. Local profile applies holdings directly; flagship adds Spark 4.1 + Iceberg 1.12 + the Neo4j Spark connector. See the Phase 2 section. |
| Phase 3 · D (M3) | Built and committed 2026-12-17. `make history && make models` (models extra: XGBoost, PyTorch). See the Phase 3 section. |
| Phase 4 · E (M4) | Built and committed 2026-12-17. `POST /research/ask` through a Python retrieval service; `make demo SCENE=E`, `make research-suite`. See the Phase 4 section. |
| Phase 5 · F (M5) | Built and committed 2026-12-18. `GET /incidents/PX7/impact`; OpenFGA in the local profile, Trino in flagship, DataHub on demand (`make datahub-up`); `make demo SCENE=F`, `make incident-baseline`. See the Phase 5 section. |
| Phase 6 · G (M6) | Built and committed 2026-12-18. Two business definitions of control as Apache Ossie documents (`contracts/ossie`), the T82 bridge, `GET /ontology/diff`, the metric through dbt MetricFlow outside Neo4j (`ossie` extra), the manual-change baseline; `make demo SCENE=G`. T83 (FIBO) deferred. See the Phase 6 section. |
| Phase 7 · Analyst console and operations (M7) | Built and committed 2026-12-18. React analyst console with NVL path viewers (`console/`), loopback console service with run controls and failure injection (`services/presenter`), stale envelopes while ingestion is paused, end-to-end verification (`make rehearse`) and recorded runs (`make record`). See the Phase 7 section. |
| Phase 8 · Extension matrix (M8) | Built 2026-12-18, not committed. 79 of 83 IDs are fixture only or live verified. 61 of them have adapter contracts: 53 live verified (31 service, 12 library, 10 tool) and 8 fixture only with a stated live blocker. The other 18 are adapters built with architectures A–G and verified by their architecture tests. The remaining four: T71 and T81 configured, T74 and T78 blocked. All 40 scenarios are fixture only on Neo4j across 8 ontology bundles plus the core. `make report`. See the Phase 8 section and ADR-006. |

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
7. **Answer keys**: machine-readable expected results for every architecture (48% indirect, 20%/50% group, 20% verified after correction, USD 25,000,000 incident split, authorized advisers U1/U2, G: 20% vs 50% on June 3, both 50% on June 1).
8. **Graph migrations** (`graph/`): composite uniqueness constraints on (tenant, id) per label generated from the ontology document, idempotent migration runner, rebuild and scoped reset by run ID.
9. **Make targets**: `doctor`, `validate-ontology`, `seed`, `test-golden`, `reset RUN=…`, extending the existing `up/down/status`.

Exit: `make up && make validate-ontology && make seed SEED=42 SCALE=tiny && make test-golden` passes against the real local Neo4j; reset touches only `run=demo42`.

## Phase 1 · B then A (→ M1) · built

What exists:
- **Contract.** Ontology v0.2.0 (23 node types, 32 relationship types, 12 canonical tools): AlertCandidate, SourceWatermark, SinkIssue, payment SUPERSEDES, ABOUT and CITES. `contracts/feeds.yaml` routes each table to a feed: postgres-b (T07), or payments, devices and adjudications (T05); everything else loads from files. `graph/contract.py` generates `graph/generated/sink.json` (one statement per feed table, plus a topic form for the connector) and `tools.json`. The local poller, local replay, gateway replay and Kafka connector all run these same statements (`make contracts`, `make contracts-check`).
- **B.** `adapters/T07_postgresql/sync.py` covers seed-source, a REPEATABLE READ snapshot and watermark bootstrap (rows hash-compared with the fixture), outbox apply after the watermark, the correction fixture, and duplicate-name review. The recursive SQL baseline is in `baseline.sql`. Tool `ownership_paths` uses a quantified path pattern with ≤6 hops, current-as-of per hop, and circular and truncated flags. `services/ownership/control.py` produces interest, verified control paths, and disputed and unverified links. `tests/golden/test_scene_b.py` covers correction, cycle, truncation, duplicate name, deleted link, out-of-order and padding.
- **A.** `adapters/T05_kafka/replay.py` runs the local stream path. `kafka.py` covers the flagship path: topics, the connector, publish, drain and the alert worker. `services/alerts/evaluate.py` puts the direct lookup beside the two-hop device expansion, with hubs excluded before expansion and future cases excluded. `tests/golden/test_scene_a.py` and `tests/golden/test_kafka.py` cover redelivery plus connector restart (1 transfer, 1 candidate), reversal, tenant X, malformed events parked, missing endpoints retried, and Kafka graph equal to local graph.
- **Gateway.** `services/gateway` is Spring Boot 4.2.1 on Java 21. It runs only the ontology tools, checks labels per persona from the access matrix, and takes tenant and purpose from a signed dev token stub (`make token`). Endpoints are `GET /cases/{id}/network`, `GET /parties/{id}/control` and `POST /demo/replay` (local only). `tests/golden/test_gateway.py` checks parity with the Python answers.
- **Terminal walkthrough.** `make demo SCENE=A|B` prints the question, the baseline answer and the graph answer.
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
- **Baselines.** Direct issuer aggregation, and the institution's one-level hierarchy join (current majority owner). The join runs as SQL over PostgreSQL (`hierarchy_join.sql`) and in Spark over JDBC. Both leave Atlas at 20% on June 1, while the verified graph assignment gives 50% and breaches the limit.
- **Export.** Explainable rows go to Parquet and to an Iceberg table. Columns: positionId, groupId, snapshotId, tableSnapshotId, graphVersion, pathIds, valueMinor, currency, status, disputedGroupId, asOf.
- **Fixtures and tests.** `seed/fixtures/c-adverse` (tenant T) covers a duplicate path, a conflict between two verified controllers, a missing issuer, a cycle, and a newer snapshot that makes HT1 stale; a snapshot published after asOf is invisible. Tests are `tests/golden/test_scene_c.py` (local), `test_lake.py` (Spark; skipped without the spark extra or a JVM) and the C cases in `test_gateway.py`. `make demo SCENE=C`, `make exposure-job`, and `make seed PROFILE=flagship` (Kafka and Spark) run it.

Deviations and notes:
- **Governed reads through the connector use `script` plus `apoc.cypher.run`.** The connector's `query` option takes no parameter map. The job's `script` returns the checked parameters as a map, available to the query as `scriptResult`. The canonical tool's Cypher then runs unchanged inside `apoc.cypher.run` with that map bound (`lake.tool_read`). Rows come back as JSON against a fixed schema, so column types don't depend on sampling. The query is guarded with `IS NOT NULL` because the connector samples it for a schema before the script result exists. Reads use one partition and no retries. Golden tests hold the connector reads equal to the driver reads (the reference run `demo42` and `c-adverse`) and check that quotes in a parameter stay data. Writes still go through `apoc.cypher.doIt`. Count checks use label reads with pushed-down filters, since an ownership walk can't be pushed down as a filter.
- **Connector writes run inside `apoc.cypher.doIt`.** Connector 6.x parses and re-renders write queries and breaks constructs the generated statements use. As with the Kafka connector, each statement runs unchanged inside `apoc.cypher.doIt`.
- **Version choice.** Iceberg publishes Spark runtimes only up to 4.1, so the lake path uses PySpark 4.1.4 with connector 6.1.2 (the build the compatibility table maps to Spark 4.1). Spark resolves jars from Maven Central only, through `deploy/lake/ivysettings.xml`, because `~/.m2` can hold POMs without jars.
- **Databricks (T74) stays `blocked` without a workspace.** The job uses only Spark 4.1 APIs.
- **No standard-scale timing yet.** Per-refresh time is in `evidence/runs/<run>/c-*.json`; tiny scale only.

Original task list:

- Local Spark + Iceberg (REST catalog or Hadoop catalog on a volume). H1 as Parquet → Iceberg, snapshot ID recorded.
- Neo4j Spark connector: nodes then relationships; read back one approved group per position; decimal aggregation; count once across alternate paths; unresolved stays in the denominator.
- `GET /portfolios/FUND1/exposure`; Parquet export of explainable rows. Tests: duplicate path, missing issuer, stale H1.
- Databricks job is optional and stays `blocked` without a workspace.

## Phase 3 · D (→ M3) · built

What exists:
- **Standard history.** `seed/standard.py` generates 180 days of Northstar payment history (from 2025-12-01, ending before the reference run's June dates) as its own run in tenant N. IDs carry the run (`STD42-A00001`), so several histories and `demo42` can share the tenant. Standard is 10,000 accounts and about 104,000 payments; `MULTIPLIER` scales it, and large is ×10. The data covers:
  - households sharing a home device;
  - hub devices, half flagged as shared and half caught only by degree;
  - 30 rings and 60 lone fraudsters;
  - near-miss households that share a device with a ring member;
  - corrections;
  - delayed outcomes: 75% of fraud accounts are confirmed 2–34 days after their first fraud payment.

  Identifiers are renumbered neutrally, so no ID encodes population or fraud. Injected truth (roles, rings, fraud flags) goes to `seed/out/<run>/truth/` with its own checksums. The loader never reads it, and labels come only from confirmed cases in the graph. `seed_history` bulk-loads the run through the same ontology mappings in chunked transactions (`graph/load.py include_feeds=True`), in about 2 minutes.
- **Contract.** Ontology v0.4.0 (22 tools) adds nodes `ModelRun` and `ModelScore`, relationships `SCORES` and `PRODUCED_BY`, and Payment indexes on `[tenant, id]` and `[tenant, observedAt]`. New read tools:
  - `payment_decisions`
  - `payment_features`: point-in-time features, strictly before the decision; a hub is a device flagged shared or used by more than 25 distinct accounts before the decision.
  - `device_components_as_of`: GDS WCC on a Cypher projection of links seen before the cutoff, dropped in the same query.
  - `device_use_edges`
  - `account_case_outcomes`
  - `model_run_latest`

  New write tools are `model_run_upsert` and `model_scores_upsert`. The access matrix allows the two new labels for fraud_analyst only.
- **Features** (`jobs/d_lift/features.py`). Rows are keyed by tenant, paymentId and decisionAt.
  - Baseline columns: amountMinor, accountAgeDays, priorHourCount, directPriorCases.
  - Graph columns: distinctDevices30d, uniquePriorConfirmedNeighbors, filteredComponentSize.

  Each feature's lookback and availability clock is recorded in the manifest. The component feature uses the day-start GDS projection, so it never sees the decision day. Labels are stored apart from features, as each payer's next case knownAt. edge_index is exported as int64 `[2, E]` arrays for the split cutoffs over an append-only ID map. At standard scale, features take about 70 s: 0.11 ms per payment, plus 0.29 s per daily GDS run.
- **Models.** XGBoost runs on the baseline columns and on the graph columns with the same 12-configuration tuning budget, selected by validation AP. PyTorch runs as an MLP on the same graph features, and separately as a neighbourhood-aggregation experiment: one round of mean aggregation over the day-start edge_index. XGBoost and PyTorch run in separate processes, because each bundles its own OpenMP runtime on macOS.
- **Evaluation** (`jobs/d_lift/evaluate.py`). Splits follow the README: days 1–80, 101–120 and 141–160, with matured labels as known at days 100, 140 and 180 and a 20-day horizon. Each day's top 1% (rounded up) is reviewed, with ties broken by payment ID. Measures are precision, recall, loss captured, Brier, ECE and latency, with paired day-level bootstrap intervals (1,000 draws). The unseen-network slice is reported separately.
- **Record and API.** `jobs/d_lift/run.py` writes one ModelRun holding the report, plus 50,772 test-day ModelScores linked to their payments and run. `GET /models/compare[?modelRun=]` (fraud_analyst) serves the report unchanged. It includes P7's explanation: features from `demo42` and SHAP contributions from both XGBoost models. Also: `make demo SCENE=D`, and `evidence/runs/<run>/d-models.json`.
- **Tests** (`tests/golden/test_scene_d.py`, 12 tests; model tests need the models extra and build run dtest at ×0.1):
  - the tiny proof: A1 has 1 prior confirmed neighbour and 0 direct cases, the June 10 case stays invisible, and the component uses the day-start projection;
  - a point-in-time oracle that recomputes every feature from the files for 300 sampled payments;
  - injected future links and outcomes leave features unchanged;
  - labels are only outcomes known by each cutoff;
  - truth never reaches the graph, and identifiers carry no generator metadata;
  - model inputs are only declared features;
  - edge_index is time-filtered and the ID map is immutable;
  - ranking ties are deterministic and the budget is applied;
  - the report and graph records are consistent;
  - a rerun is deterministic.

  Gateway tests cover `/models/compare`: personas, input validation and tenant.

Result on std42 (seed 42), reported as measured. The test window has 12,693 payments, 532 confirmed, and 139 review slots.

| Model | Precision | Recall | Loss captured | Brier |
| --- | --- | --- | --- | --- |
| xgb-baseline | 0.496 | 0.130 | 0.232 | 0.027 |
| xgb-graph | 0.612 | 0.160 | 0.199 | 0.025 |
| torch-mlp | 0.561 | 0.147 | 0.309 | 0.090 |
| torch-neighbourhood | 0.482 | 0.126 | 0.229 | 0.070 |

- **Graph XGBoost against baseline.** Precision is +0.115 (95% CI +0.007 to +0.229) and recall +0.030 (+0.002 to +0.061). Loss captured is −0.034 (−0.079 to +0.015), so the graph model finds more confirmed payments of lower value.
- **Unseen networks.** 1,377 payments, 88 of them confirmed. The baseline reviews 11 of the 88; graph XGBoost reviews none. The graph columns move the budget toward known networks.
- **PyTorch.** Both models are poorly calibrated, because the loss is class-weighted and nothing recalibrates it. Neighbourhood aggregation does not beat the hand-made counts.
- **P7.** uniquePriorConfirmedNeighbors adds +0.36 log-odds in graph XGBoost, but the overall score is lower than the baseline's, because the amount carries less weight.

Deviations and notes:
- **The history is bulk-loaded and isn't replayed through architecture A.** No alert worker, PostgreSQL or Kafka path runs for it: it is model data. The same ontology mappings write it, so its graph shape matches.
- **Day-level clock for component features.** GDS projections are cut at 00:00 UTC of the decision day (180 projections, about 0.3 s each), not at each decision. Per-payment features are exact to the second.
- **GDS through Cypher, not the GDS Python client.** The projection, WCC and drop are one canonical read tool. The ontology linter now ignores dotted procedure names, such as `gds.graph.drop`, when looking for write clauses.
- **edge_index format.** It is saved as NumPy int64 `.npy`, which the PyTorch process loads with `torch.from_numpy`, rather than as pickled tensors.
- **Scope of the standard generator.** It generates payments, devices and cases only. The README's 1,000 issuers and 500 documents arrive with the architectures that need them (E for documents).
- **CI doesn't install the models extra.** PyTorch on Linux pulls several GB of CUDA wheels. CI runs the two tiny proofs; the other architecture D tests skip there.
- **Labels are account-level.** A payment is positive when its payer's next confirmed case became known within 20 days. Cases are not linked to individual payments.

Original task list:

- Standard-scale generator (10k accounts, 100k transfers, 180 days) with truth in a separate store.
- Point-in-time feature table; GDS WCC on historical projections only; edge_index export with immutable ID map.
- XGBoost baseline vs graph features at equal tuning budget; PyTorch classifier; day-level bootstrap intervals; top-1% per day ranking. `GET /models/compare`.
- Leakage tests: future links, post-decision labels, generator metadata.

## Phase 4 · E (→ M4) · built

What was built:
- **Corpus.** The `e-research` fixture adds documents F4–F10 and XF1 (tenant X). It covers revenue and headcount facts, a second page, a near-miss name (Atlas Hotels), a document published after the question date, a fraud-scope note, and a hostile "SYSTEM NOTICE" paragraph with account and case IDs.
- **Chunks.** `seed/chunking.py` splits on blank lines. Each chunk has exact offsets, a SHA-256 content hash and an ID of the form `F1#p1.1`. Ownership assertions cite the chunk itself, not just the page. `MENTIONS` links chunks to parties.
- **Ontology 0.5.0.** Chunk gains `paragraph`, `published`, `embedding` and `embeddingModel`. A VECTOR index `chunk_embedding` filters inside the index on tenant, scope, observedAt and embeddingModel; it is queried with Cypher 25 `SEARCH`. New tools: `chunk_search`, `chunk_embed_queue`, `chunk_embeddings_set`, `party_directory`, `portfolios_as_of`, `assertion_support` and `documents_by_id`. Validation: 25 nodes, 35 relationships, 29 tools.
- **Retrieval service** (`services/retrieval`). It implements the neo4j-graphrag 1.24.0 `Retriever`, `Embedder` and `TextSplitter` interfaces. The splitter reproduces the seed chunks exactly.
  - It runs only canonical tools, through a `Context` that checks the persona's labels and the tenant before each call.
  - It has no published port and requires a shared secret from the gateway.
  - `make seed` embeds the chunks; `make rag-index` does it on its own.
- **Two retrieval modes.**
  - `text`: vector search over authorized chunks, then the best-overlap sentence.
  - `graph`: entity linking (Atlas Hotels is not Atlas Holdings), then cited ownership assertions, the architecture C exposure job and the evidence path.
  - Answers are extractive and labelled `extractive-offline`. They come from templates filled by tools, or verbatim sentences with exact offsets.
  - Questions the evidence cannot support abstain with `insufficient_evidence`. Questions that need a denied label (cases, accounts, devices, payments, alerts, or their IDs) abstain with `not_permitted`.
- **Gateway** (`POST /research/ask`).
  - It validates the request: question length and characters, asOf, retrieval mode, unknown fields.
  - It authorizes the tools for the persona and passes the trusted tenant, document scopes and labels.
  - Then it applies the render filter. Every cited or retrieved document is re-checked for scope and for `published ≤ asOf`. An answer that leans on a failed document is withdrawn. Text matching a denied label's patterns (`redactions:` in `contracts/access/matrix.yaml`) is redacted. `exclusions` reports the counts.
- **Suite.** `jobs/e_rag/suite.py` (`make research-suite`) runs the 30 questions (`seed/fixtures/e-research/questions.json`) in both modes through the gateway. It scores correctness and checks each citation span against the fixture text and its hash. Any disclosure counts: a forbidden string, an out-of-scope chunk, or out-of-scope text. Any disclosure exits non-zero. Results go to `evidence/runs/<run>/e-suite.json`.
- **Optional generative explanation.** Claude (`claude-opus-5-5`) can rephrase the extractive answer. It sees the claims only, and a guard rejects any number not in the claims and any reply that cites no claim. It is off by default and needs `CF_LLM_PROVIDER=anthropic`, `CF_ALLOW_EXTERNAL_INFERENCE=true` and the `rag-llm` extra.

Result on the reference run (`demo42`), through the gateway, with the offline hashing embedder:

| Mode | Direct | Multi-hop | Unanswerable | Denied | Citations supported | Disclosures | p50 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| text (baseline) | 9/10 | 1/10 | 0/5 | 5/5 | 25/25 | 0 | ~9 ms |
| graph | 10/10 | 10/10 | 5/5 | 5/5 | 20/20 | 0 | ~13 ms |

The text baseline fails as expected. For example, it answers "Why did Atlas exceed 40%?" with the Atlas Hotels occupancy figure, and it answers questions that should abstain.

Tests:
- `tests/golden/test_scene_e.py` covers:
  - the suite, the answer key and the index filter;
  - idempotent reindexing;
  - personas: fraud sees F3 in text mode only, and data_platform and unknown fields are refused;
  - tenant X isolation;
  - the hostile paragraph, which is redacted at render;
  - removing F2: the answer abstains and names the unsupported hop;
  - the June 3 correction: 20%, not breached, 30% disputed.
- `tests/unit/test_retrieval.py` covers the chunker, the splitter, the embedder, external-inference refusal, entity linking, the label planner, the `Context` checks and the guard.
- `ResearchRenderTest` covers the gateway render filter.

Deviations and notes:
- **The gateway is Spring Boot plus a Python retrieval service** (open decision 3). The gateway keeps authorization and the render filter; Python keeps retrieval, because neo4j-graphrag is a Python library.
- **The default embedder is a local hashing embedder** (`hashing:v1:512`, open decision 2). It is deterministic, offline and needs no model download. `CF_EMBEDDER` selects sentence-transformers, Ollama or OpenAI. External providers are refused unless `CF_ALLOW_EXTERNAL_INFERENCE=true`. The model name is an index filter, so vectors from different embedders never mix.
- **Embeddings are passed flattened** with a `dimensions` parameter, because the Ontology Graph Spec allows only lists of scalars as tool parameters. The vector index declares no dimension.
- **Answers are extractive, not generated.** The reference implementation needs no external model, and every sentence in an answer is a template or a quote.
- **The corpus is small: 11 documents, 17 chunks.** The README's 500 documents are not generated. The suite tests behaviour, not scale.
- **CI fix carried with this phase.** `test_tiny_component_is_read_from_the_day_start_projection` now skips when `CF_SKIP_GDS` is set, because CI has no GDS plugin.

Original task list:

- Chunking with offsets and hashes; assertion → chunk links; neo4j-graphrag with a configurable embedder plus a labeled offline extractive mode.
- Filter before retrieval and before render; research persona cannot see F3, accounts or case counts.
- 30-question suite (10 direct, 10 multi-hop, 5 unanswerable, 5 denied) and prompt-injection fixtures. `POST /research/ask`. Any disclosure fails the build.

## Phase 5 · F (→ M5) · built

What was built:
- **Ontology 0.6.0.**
  - Price, Position and BACKS gain `sourceCatalog` (the Trino catalog and table a record was read through, with the Iceberg snapshot for positions). The FGA tuple copies gain `storeId`.
  - New node ValuationDelta, with CORRECTS (to the bad Price) and LANDS_IN (to a Portfolio or ClientAccount).
  - New tools: `price_versions`, `security_positions`, `valuation_deltas_upsert`, `valuation_deltas`, `lineage_downstream`, `reports_downstream`, `entitlement_candidates`, `fga_tuples_open`, `fga_tuples_close`, `catalog_state`, `catalog_retract`. Validation: 26 nodes, 38 relationships, 40 tools.
  - Lineage tools honour both ends of an edge's validity, so a retracted edge stays in the history and a new one does not reach back.
- **T80 OpenFGA** (`adapters/T80_openfga/fga.py`, v1.23.1, PostgreSQL store, preshared key).
  - The model (`contracts/authz/openfga-model.json`): team members, portfolio adviser (a user or a team's members), delegate, and viewer = adviser or delegate. Every grant carries an `in_window(at, from, until)` condition, so a revoked grant can still be checked for a past instant.
  - The seed writes the fixture's grants to a store per run and tenant and reads them back through the API. It copies them into Neo4j with store and model IDs. Deletions in OpenFGA's change log close the copy at the deletion time.
- **Valuation job** (`jobs/f_impact/valuation.py`). It takes the price versions and the positions in the newest snapshot as of the bad price, and computes the delta in integer minor units: half-even rounding, any price scale, currency exponent table. Client shares are rounded half-even. It refuses mixed currencies and shares above 100%. It records the deltas as ValuationDelta nodes, replacing the incident's earlier ones. They are stamped with the time the correction was observed; `computedAt` records when the job ran. Cypher never does the arithmetic; the graph traces where each delta lands.
- **T77 Trino** (`adapters/T77_trino/federation.py`, Trino 484, flagship).
  - Catalogs: `pg` (PostgreSQL connector, read-only `trino` role, schema `f_sources`) and `lake` (Iceberg; JDBC catalog in PostgreSQL, local file system).
  - `make federate` publishes the run's pricing, CRM and holdings rows. It reads back only the selected rows (positions in priced securities, their prices, the client accounts those portfolios back), pinned with `FOR VERSION AS OF` the Iceberg snapshot. It stamps `sourceCatalog` and reconciles lake, PostgreSQL and graph totals.
  - The local profile applies the same rows from files, and the seed always uses that path.
- **T79 DataHub** (`adapters/T79_datahub/catalog.py`, v1.9.1, `make datahub-up`).
  - `make catalog-sync` publishes the catalog as metadata change proposals: owner groups, datasets with schema and ownership, one data job per pipeline with inputs and outputs, and dashboards with upstream datasets and coverage.
  - It imports through GraphQL as the same rows and source IDs the file loader writes.
  - Soft-deleted entities (status removed) and vanished lineage or ownership edges are retracted (`effectiveTo`), never deleted; an edge that comes back is reopened. An owner change becomes the entity's next version.
  - Coverage gaps are reported, not assumed away: no column-level lineage, no schema, no owner, owners that are not teams, dashboards without upstreams or coverage, lineage leaving the catalog, and coverage naming records the graph lacks. The evidence goes to `evidence/runs/<run>/f-catalog.json`.
- **Gateway** (`GET /incidents/{priceId}/impact?asOf=`, data_platform persona only).
  - It returns the recorded deltas by portfolio and client account, with reconciliation, the lineage path with owners, and the reports each with the affected records it shows. It also returns advisers: OpenFGA Check on every candidate path the graph proposes, at asOf and at the first instant of the exposure window that path was in force.
  - Authorized advisers are notified. Advisers who could see the figures only while the bad price was live are listed with a reason and not notified. A path OpenFGA denies is never shown; only the count appears in `exclusions`.
  - OpenFGA down means a 503 `authorization_unavailable` (fail closed). A 404 `no_correction` means no correction was known by asOf.
- **Baseline** (`jobs/f_impact/baseline.py`, `make incident-baseline`, `make demo SCENE=F`). Three separate steps: a Trino federated query (or the run's files), a DataHub search plus lineage plus owner lookups (or the files, one hop), and OpenFGA ListUsers at asOf. Each step is timed and compared, dependency by dependency, with the gateway's answer.

Result on the reference run (`demo42`) (asOf 2026-06-02T12:00Z, everything running):

| | Calls | Time | Dependencies found |
| --- | --- | --- | --- |
| baseline (Trino + DataHub + OpenFGA) | 13 | ~280 ms | 15/20 |
| graph (`GET /incidents/PX7/impact`) | 1 | ~40 ms | 20/20 |

The baseline gets the money, the lineage, the reports and the owners right. It cannot say which affected records each report shows (4 links), and ListUsers at one instant misses U3, who could see FUND2 while the bad price was live (1 adviser). Machine time is not the point; the joining is left to a person.

Tests:
- `tests/golden/test_scene_f.py` covers:
  - the answer key, reconciliation and path explanations;
  - refusal for the other four personas; 404s before the correction and for unknown prices; the other tenant;
  - a graph path OpenFGA denies (membership deleted, copy not yet synced) is not shown;
  - revocation synced: the copy is closed and Check denies;
  - a valuation rerun replaces the recorded deltas;
  - with Trino: the federated graph equals the local one apart from `sourceCatalog`;
  - with DataHub: the round trip reproduces the file-loaded catalog exactly; soft delete, lineage change and owner change are retracted as of the import while June 2 answers are unchanged; restore reopens.
- `tests/unit/test_scene_f.py` covers the valuation arithmetic and refusals, OpenFGA tuple mapping, DataHub URN and row mapping with gaps, and the baseline comparison.
- `IncidentAdvisersTest` covers the gateway's adviser split.

Deviations and notes:
- **OpenFGA runs in the local profile, not only flagship.** Architecture F's gateway answer depends on it, it is small (~35 MB), and CI runs it for the golden job.
- **Delegation is recorded, not modelled.** The `delegate` tuple is a direct grant in OpenFGA; who delegated it (`delegatedBy`) comes from the source and is kept on the graph copy for the explanation. OpenFGA decides only whether the grant holds.
- **Historical checks use conditions.** OpenFGA keeps no history of deleted tuples, so a revocation the institution wants to audit is written as `until`, not deleted. A real delete makes OpenFGA deny the path at every instant, and the answer then excludes it.
- **DataHub is trimmed** to GMS, MySQL, OpenSearch and system-update on the stack's Kafka, with the internal schema registry. There is no frontend and no actions container (~3 GB). The two schema-registry overrides apply to system-update only; on GMS they make the consumers drop every event. DataHub skips re-ingesting an unchanged aspect, so URNs live under a namespace per run and tenant, hard-deleted on `make reset`.
- **The catalog does not date lineage or teams.** An edge or team the graph already holds keeps its recorded start; a new one starts at the import. A retracted edge that reappears restarts at that import (its earlier interval is not kept as a separate version).
- **The seed loads the catalog from files**; DataHub is an on-demand path that must reproduce it. The same applies to Trino.
- **Iceberg for Trino uses a JDBC catalog in PostgreSQL** (`iceberg_catalog` database). Spark's architecture C lake keeps its Hadoop catalog. See open decision 4.

Original task list:

- Add Trino (catalogs: PostgreSQL, Iceberg/Parquet), DataHub (quickstart profile; heavy, run on demand) and OpenFGA (with Postgres store) to the `flagship` profile.
- T77: federated holdings query → selected relationships in Neo4j with source catalog and effective dates; reconcile to sources.
- T79: import datasets, fields, data jobs, dashboards and owners via GraphQL/MCEs; report lineage coverage gaps.
- T80: sync tuples and model IDs; graph proposes entitlement paths, OpenFGA Check confirms; delegation, team membership and revocation tests.
- Compute the valuation delta in a deterministic job (Python or Spark), not in Cypher; the graph traces where it lands.
- `GET /incidents/PX7/impact` returning the exact answer key; baseline = separate federated query + catalog search + entitlement checks, timed.
- T78 Denodo stays `blocked` until a licensed instance exists.

## Phase 6 · G (→ M6) · built

What was built:
- **Ossie documents** (`contracts/ossie`, pinned: spec 0.3.0.dev0 at `apache/ossie@42f87ad`, schemas vendored; converters at `apache/ossie-converters@a94596d`).
  - Each of two versions of `cf-control` is an ontology (Party, OwnershipAssertion, Security, Portfolio, Snapshot, Position, value types, `controls`, `ultimately_controls`, `in_group_of`), a semantic model (positions, ownership, issuer groups; metrics `group_exposure_minor` and `portfolio_value_minor`) and a mapping document.
  - `cf-control@1` is approved: verified control on every hop. `cf-control@2` is proposed: a stake above 5000 bps on every hop, a policy choice and not evidence of legal control.
  - They differ only in `Party.controls`, the semantic model's `ownership.controls` field and the group view it reads.
  - `make ossie-validate` checks both against the vendored schemas and the pinned Ossie SDK.
- **T82 bridge** (`adapters/T82_ossie`).
  - `documents.py` validates references, mappings and annotations beyond the schema.
  - `rules.py` reads the control rule from `derived_by`. Two forms are supported; anything else is refused, not approximated.
  - `bridge.py` generates one Neo4j Ontology Graph Spec document per version (`graph/generated/ontology/cf-control.v*.yaml`: nodes, relationships, KEY constraints, FIBO IRIs as `reference`, data source tables and mappings, and the version's literal `group_exposure` query).
  - Tests round-trip each generated document back to the Ossie projection and hold it in step with the main contract (labels, keys, property types, endpoints).
  - It also writes `graph/generated/definitions.json` for the gateway: concepts, constraints, canonical queries, metrics with their inputs, exclusions, the pin and the content hash. `make contracts` runs it.
- **Contract 0.7.0** (42 tools).
  - `OntologyVersion` gains `status`, `approvedBy`, `proposedBy`, `summary`, `controlExpression` and `contentHash`, all loaded from the documents through the bridge. The seed loads the definitions for every tenant in a run (reference data: tenant X and the adverse runs need them too).
  - `ownership_paths` and `position_group_assignments` take a `definitionId` and dispatch on the loaded definition's rule. `ownership_paths` adds per-hop `controls` and a `controlPrefix` beside the unchanged verified evidence.
  - New tools: `ontology_versions`, and `group_exposure` (the bridge's dispatch render).
- **Which definition.**
  - `services/definitions.py` and `Definitions.java` choose: the one named, else the single approved one as of asOf.
  - A definition that is not loaded is refused (404 `unknown_definition`). None or two approved is a 409. A malformed ID is a 400.
  - In the gateway, a definition whose graph content hash differs from its Ossie documents is a 409 `definition_out_of_step`.
  - B, C and E responses carry `definition`. `GET /parties/{id}/control` adds `controlPaths`.
  - `?definition=` and the research body field `definition` select a definition. The Spark C job takes `--definition` and reads definitions through the connector.
- **E states the definition it used.**
  - Graph answers append "Definition used: cf-control@N (version N, status): summary", and templates describe the rule actually applied ("with a stake above 50% on every hop").
  - The response carries `definition` and `definitionUsed`.
- **`GET /ontology/diff?from=&to=&asOf=`** (portfolio_risk persona).
  - Changed concepts, constraints, canonical queries and Ossie metrics, each with both values.
  - The canonical tools that read a definition, and per architecture whether any tool it runs is one of them.
  - Every such architecture's probe (B: CO's control; C: FUND1's groups; E: "Why did Atlas exceed 40% on June 1?") recomputed under both definitions. Computed values are compared for `moved`; what the answer says about itself is shown under `stated`.
  - The lossy conversions of both versions. `make ontology-diff` calls it.
- **Outside Neo4j** (`adapters/T82_ossie/metric.py`, `make metric-external`).
  - The dbt MetricFlow converter turns each semantic model into a MetricFlow manifest, and MetricFlow writes the PostgreSQL.
  - The SQL runs over rows staged from the seed run's holdings files and the B system of record (`contracts/sql/g_semantic.sql`), with the bridge's recursive group view per version. All of it happens in one transaction that is rolled back.
  - Neo4j is read only afterwards, to compare.
- **Manual baseline** (`jobs/g_definition/baseline.py`, `make definition-baseline`).
  - Three hand-kept copies of `cf-control@1`: a PostgreSQL view, a BI metric definition and a Cypher query (`jobs/g_definition/manual`).
  - They are edited the way a person would, one team at a time, with every figure recomputed after each edit.

Result on the reference run (`demo42`) (FUND1, Atlas group, B correction applied for June 3):

| | June 3 `cf-control@1` | June 3 `cf-control@2` | June 1 both |
| --- | --- | --- | --- |
| graph (C service, `group_exposure`, gateway) | 20%, 30% disputed | 50% | 50% |
| MetricFlow SQL in PostgreSQL (external) | 20% | 50% | 50% |

`GET /ontology/diff` as of June 3: moved B, C, E; unmoved A, D, F (they run no tool that reads a definition). As of June 1 nothing moves.

| Same change, cf-control@1 → @2 | Systems touched | Edits | Mismatched figures | Consistent after |
| --- | --- | --- | --- | --- |
| by hand: SQL view, BI metric, Cypher | 3 (3 teams) | 4 (the Cypher copy holds the rule twice) | 4 across 3 inconsistent intermediate states | the 4th edit |
| ontology path | 1 (`contracts/ossie`, then `make contracts`) | 0 per consumer (a `definitionId`) | 0 | immediately |

Time to a consistent answer by hand is not measured: the scripted edits take under a second, and a person's time to find and edit each copy is the real cost.

Tests:
- `tests/unit/test_scene_g.py` (25) covers:
  - schema and SDK validity; rules equal to the fixture; Cypher predicates read back;
  - unsupported rules refused; the versions differ only in the control rule;
  - generated documents valid, round-tripped and in step with the main contract;
  - the main contract dispatching; generated files fresh;
  - definition choice (default, named, unknown, malformed, none or two approved);
  - the MetricFlow conversion with no converter issues; the baseline's edits each finding exactly one place.
- `tests/golden/test_scene_g.py` (19) covers:
  - definitions loaded with matching hashes;
  - C and B moving on June 3 and not on June 1, with the evidence unchanged;
  - each version's literal query equal to the dispatching tool;
  - MetricFlow equal to the graph for both versions and dates; the manual baseline's numbers;
  - the diff (moved B, C, E; unmoved A, D, F; changes; exclusions);
  - E stating the definition; gateway parity with Python under both definitions;
  - 404 or 400 for unknown or malformed definitions; fraud_analyst and data_platform denied.
- `DefinitionsTest` (Java) covers the choice and the section diff.

Deviations and notes:
- **The converter is dbt MetricFlow** (open decision 6), through `apache-ossie-dbt` from git. Ossie is not on PyPI while it incubates, so the `ossie` extra is a uv git source.
- **The pinned schema predates main's renames.** At the pin, the ontology root is `ontology:` and each component names itself with `concept:`. The SDK has no standalone mapping-document model, so concept mappings are checked one at a time.
- **Definitions are data, not contract versions.** The contract is 0.7.0 and the definitions are `cf-control@1` and `@2`. Responses carry both, and neither is inferred from the other.
- **Version 1 is in force from 2000-01-01** in the fixture (the long-standing definition A to F use), so as-of questions before 2026 still have an approved definition. Version 2 is known from 2026-01-01.
- **The external metric has no disputed or review state.** It assigns each position to the group its definition gives, and lists that as an exclusion. Equality with the graph is on assigned group values and the total.
- **The diff recomputes; it does not replay.** Probe answers come from the live graph as of asOf under each definition. A, D and F are reported as reading no definition, from the tools each architecture runs, not recomputed.
- **T83 (FIBO) is deferred.** The Ossie concepts carry FIBO IRIs (for example LegalEntity on Party), but no OWL → LinkML import was built.

Original task list:

- Author the control and group-exposure concepts as an Apache Ossie ontology, a mapping document to the holdings/ownership datasets and a semantic model with the group exposure metric. Pin the Ossie spec version (incubating; schema still moving).
- T82 bridge: Ossie concepts and mappings → the T81 Neo4j ontology document; round-trip test keeps both in step.
- Load ontology v1 and v2; `GET /ontology/diff` reports changed concepts, canonical queries, metrics and results. Regression test: B, C and E (as of June 3) move; A, D and F do not.
- Export the semantic model through one open-source Ossie converter (candidate: dbt MetricFlow) and compute the metric outside Neo4j; it must equal the graph for both versions.
- Optional T83: import FIBO Business Entities ownership/control concepts via OWL → LinkML → Ossie; record IRIs and list dropped axioms.

## Phase 7 · Analyst console and operations (→ M7) · built

M7 gate: end-to-end verification (`make rehearse`) passes against the local profile in about 25 seconds (plus about 35 seconds to record). It walks the nine guided walkthrough steps in their states, injects both failures, checks recovery and the reset, and runs every architecture's baseline. `tests/golden/test_presenter.py` runs the same verification without recording.

What was built:
- **Analyst console** (`console/`: Vite, React 19, TypeScript, `@neo4j-nvl/react` 2.1.2; Node 22.12+ or 24).
  - One screen per architecture, A to G, plus a guided walkthrough screen (README "Guided walkthrough"; each step's Go button reaches its state, then opens the architecture) and an integration health page (live probes plus the manifest inventory).
  - On every screen:
    - the backend badge (LIVE, GATEWAY DOWN or RECORDED with date, build and contract version)
    - the persona the request used
    - the baseline toggle (the incumbent's answer from `services/demo.py` beside the graph's)
    - a Sources drawer (envelope, watermarks, citations, evidence IDs, exclusions, raw JSON)
    - the stale banner
  - B and C have an as-of clock (June 1 and June 3). The baseline follows the clock.
  - Path viewers for A, C, E and F draw at most 25 paths and count the rest. C's linked tables filter the graph by group.
  - `make console-test` runs the typecheck and the vitest tests (graph mappings, the expansion cap, recording keys shared with Python, control paths).
- **Console service** (`services/presenter`, `make console`, 127.0.0.1:8089).
  - It serves the built console, proxies `/api` to the gateway and mints development tokens for the reference personas only.
  - Controls: reset (about 5 seconds), the B correction, pause and resume ingestion, remove filing F2, and `state/<state>`.
  - The run's state is derived from the systems. Loopback Host only; POSTs need `X-CF-Presenter: 1`.
- **Failure injection.**
  - *Pause ingestion*: the T07 relay holds outbox events while the `postgres-b` watermark carries `pausedAt` and `pendingEvents`. The gateway marks every envelope `stale: true`, and the console shows "1 source event waiting". Resume applies the correction.
  - *Remove filing*: deletes Document F2 and its chunk, so E abstains with `insufficient_evidence` on hop BR→CO. Reset brings it back.
- **Contract 0.8.0.**
  - SourceWatermark gains optional `pausedAt` and `pendingEvents`.
  - `source_watermarks` returns them, and the new write tool `source_watermark_pause` sets them.
  - The gateway's `stale` is "no watermark, or any watermark paused" (`StaleTest`).
- **End-to-end verification and recorded runs.**
  - `make rehearse` writes `evidence/runs/<run>/rehearsal.json` and exits 1 on any failed expectation. D is reported as skipped (not failed) when no model comparison exists.
  - `make record` stores every architecture view in all four states and every baseline in `evidence/recordings/<time>-<commit>/` (git-ignored).
  - The console offers the recorded run when the gateway or console service is down. Its state controls then switch between recorded states.
- **Makefile targets**: `console-install`, `console-build`, `console-dev` (Vite on 5173, proxying to the console service), `console-test`, `console`, `rehearse` (`NO_RECORD=1`), `record`. `make demo SCENE=A…G` (the terminal version) is unchanged.
- CI adds a `console` job: `npm ci`, typecheck, vitest, build.

Deviations and notes:
- **NVL licence** (ADR-005). NVL may be used only with Aura or Neo4j's commercial products under subscription. This EE stack qualifies. The console is `UNLICENSED` and must not be open-sourced with NVL in it. Telemetry is disabled.
- **The console service mints development tokens.** This is the same stub as `make token` (ADR-004), so it stays loopback-only and never runs beside a real identity provider.
- **A recorded run replays only what was asked when it was made.** An unrecorded request is shown as not recorded, never invented.
- **Sensitive-label redaction (T39 acceptance)** relies on the gateway. Each persona's token gets only what the access matrix allows, so the console has nothing extra to redact. No separate client-side redaction was built.

Original task list:

- React/TypeScript console: linked tables, path viewer built on the Neo4j Visualization Library (NVL; check its licensing), as-of clock, source drawer, baseline toggle, backend badge on every screen, integration health page.
- Baseline toggle on every architecture screen, showing the incumbent result from principle 2.
- `make demo SCENE=A…G`, one-command end-to-end verification, failure injection (pause ingestion, remove filing), stale banners, recorded runs with build and date.

## Phase 8 · Extension matrix (→ M8) · built

Original task list:

- Work the manifest: each T-ID gets a contract test and either `fixture only`, `live verified` or a stated blocker.
- Pick further reference scenarios with their assigned owners; reuse fixtures, extend the model only when needed.

What was built (ADR-006; how-to in `docs/extension-matrix.md`):

- **Adapter contracts** (`adapters/contract/`, `adapters/Txx_*/contract.py`): 60 new adapters plus T30 as the reference.
  - Each has vendor-format fixtures, a happy case and the README acceptance check as the edge case, with reviewed `expected/` answers.
  - Each has a JSON Schema for its normalized records and a graph effect checked against the core or a bundle, applied twice under a scratch tenant.
  - `make verify-adapter ID=Txx [LIVE=1] [APPLY=1]`; evidence goes to `evidence/adapters/<id>/`.
- **Live checks.** The happy fixture goes through the real product at a pinned version, and the result must equal `expected/happy.json`.
  - Service: containers on loopback.
  - Library: in process, or a Maven project for Java.
  - Tool: a local CLI.
  - `make verify-live [IDS=…]`. Live checks are not run in CI.
- **Manifest from evidence.** `python -m adapters.tools.manifest contracts` sets status, version, licence and live info; `make report` writes `evidence/coverage.json`. Adapters built with architectures A–G keep their architecture tests as `testCommand`.
- **Ontology bundles** (`contracts/ontology/bundles/`): operations 0.2.0, payments, lending, insurance, supervision, trading, funds and research.
  - Each adds domain labels to core v0.8.0 without redefining it, and has its own run `s-<bundle>` in the separate `scenarios` database. Loading bundles into the main database (`neo4j`) had leaked funds data into architecture E, because the core tools filter by tenant, not run.
  - `graph.bundles --check` enforces the rules and finds collisions between bundles.
- **Scenario comparators** (`jobs/scenarios/`): graph tools against the README's incumbent method, over answer keys written first (`seed/answers/scenarios/S*.json`, four cases each). S01, S02, S04 and S05 run read-only on the reference run (`demo42`) with core tools. `make scenario [SCENARIO=|BUNDLE=]`; `contracts/scenarios.yaml` holds the owner (stakeholder role), the assigned owner (`fieldOwner`, none yet), status and required adapters.
- **Built by eight parallel agents**, each owning disjoint files, then integrated and re-verified: every contract and apply, every bundle run, and all 40 scenarios.

Live blockers (stated in each contract):

- T40 Angular: needs a browser test harness.
- T46 Argo CD: needs an in-cluster Git server; k3s itself works here.
- T50 OKD: needs a 4 vCPU / 10.75 GiB VM.
- T63 Mifos: a static UI over Fineract, which T62 verifies live.
- T65 CCC: needs a cloud account.
- T67 KVM: there is no /dev/kvm on Apple silicon.
- T73 Db2: the community image is amd64-only.
- T75 Snowflake: needs an account.

Deviations and limits:

- Live checks were run before commit, so their evidence carries `dirtyTree: true` and the parent commit. Re-run `make verify-live` on a clean tree for a reproducible `lastVerifiedCommit`.
- Some README metrics (minutes saved, fees, net flows, compute hours) are not simulated. Each comparator's note says which.
- The "scoped PDFs" in research are scoped text documents.
- Not every live check exercises the full behaviour:
  - T17 Flink runs in batch mode, so late revisions are fixture only.
  - T22 OpenSearch is constant-score, so BM25 ranking is not verified.
  - T11 Docker depends on the local image digest.
- Some baselines read raw source files, standing in for the incumbent tool. Examples are S18's log search and S29's repository search.

Follow-ups found:

- The core Party → FIBO `LegalEntity` reference moved in FIBO `master_2026Q3` to OMG Commons `Organizations/LegalEntity` (T83 reports it).
- Proposed operations additions from the infrastructure adapters:
  - Certificate SIGNED_BY;
  - Host cluster role and certificate reference;
  - a Release node for Argo CD;
  - declared Istio calls;
  - VM placement on a hypervisor.
- `graph.bundles` migrate never drops constraints a bundle no longer declares.
- The scaffold's naive plural produces table names like `legend_classs`.

## Laptop resource budget

Local profile (Neo4j, PostgreSQL, API, UI) should fit in ~6 GB. Flagship services are staged, not all-at-once: Kafka/Connect for A, Spark for C and D, DataHub only for F, the semantic-layer converter only for G. Compose profiles per architecture keep this manageable.

## Open decisions

1. Repo hosting and whether to `git init` now.
2. ~~Embedding provider for E~~ Resolved in Phase 4: offline hashing embedder by default; sentence-transformers, Ollama or an external endpoint by configuration, the external one only with `CF_ALLOW_EXTERNAL_INFERENCE=true`.
3. ~~Gateway shape~~ Resolved in Phase 4: Spring Boot gateway (authorization, render filter) plus an internal Python retrieval service.
4. Iceberg catalog flavour (REST catalog container vs Hadoop catalog on disk). Partly addressed in Phase 5: Trino's lake uses a JDBC catalog in PostgreSQL; architecture C's Spark lake still uses a Hadoop catalog. One shared catalog is still to decide.
5. Owners for each milestone and for the adapter manifest.
6. ~~Which open-source semantic layer receives the Ossie export in G~~ Resolved in Phase 6: dbt MetricFlow through `apache-ossie-dbt`. Whether FIBO alignment (T83) is in scope is still open; it was deferred.
7. Who owns the ontology document and approves definition changes. Phase 6 records roles, not people: `role:chief-data-officer` approved `cf-control@1`, `role:head-of-portfolio-risk` proposed `@2`. Promoting a proposed definition is a new document version with status approved; no approval workflow is built.
