# Connected Finance | Neo4j reference architectures for financial services

**Reference architectures and reference implementation · December 2026 · Synthetic data only**

One newly observed payment connects a fraud desk, a commercial credit team and a portfolio manager to the same company. One corrected price then shows how far a data incident travels through pipelines, portfolios, client accounts, reports and the people entitled to see them. One changed definition tests whether the graph, BI tools and the assistant still agree on what a number means. Seven reference architectures (A–G) show how Neo4j joins these systems. Each changes one fact and traces how evidence, exposure and answers follow, and each computes the incumbent method's result beside the graph result so the difference is measured, not asserted.

This document describes the architectures and the contracts the reference implementation in this repository meets: commands, APIs, fixtures, targets and tests. All data is synthetic. No credentials are included, and measurements in `evidence/` come from local runs on synthetic data, not production benchmarks.

## Start here

1. Start with the seeded, offline vertical slice. Read the architectures in **A → B → C → D → E → F → G** order. They are built in the order **B → A → C → D → E → F → G**: F reuses the holdings from C and the scoped personas from E, and G reuses the ownership and exposure results from B and C, so those two come last. The graph ontology document comes first (M0), because every architecture's constraints, mappings and queries come from it. Every commit keeps a working build.
2. The 83 catalog entries are selectable adapters, infrastructure profiles or application integrations. A–G are the release gates for the full reference build. Every other entry has an independent contract test, a documented activation path and a status badge.
3. The 40 scenarios at the end apply the same contracts and fixtures to other lines of business. Extend the domain model only when a scenario needs new facts.
4. A machine-readable manifest (`adapters/manifest.yaml`) keeps one record per catalog ID: owner, upstream version, license, supported targets, dependencies, config keys, input schema, output schema, test command, evidence artifact and last verified commit. The console's integration inventory is generated from it.

**Acceptance boundary.** The complete catalog is the roadmap. A mock passing a contract test earns _fixture only_. A running product exchanging data under test earns _live verified_ for that exact version. Use _unbuilt_, _configured_, _blocked_ and _failed_ for all other states. Display the actual backend on every screen. Never silently substitute a simulator.

### Guided walkthrough

The walkthrough runs the seven architectures in order on the reference run (`demo42`) in the analyst console. Each step changes one fact or one view, shows the result beside the incumbent baseline and names the design question it answers. `make demo SCENE=X` runs architecture X on its own.

| Step | Screen and action                                 | What the system shows                                                                                              | Design question                                           |
| ---- | ------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------- |
| A    | Select Northstar Bank and replay payment P7 twice | One payment, one alert candidate, an evidence path to a previously confirmed case                                  | What does the analyst see before opening other tools?     |
| B    | Expand the payee's owners                         | Two verified control links to Atlas Holdings. Switch to the corrected ownership sample                             | How do you find every customer affected by a new filing?  |
| C    | Open the portfolio view                           | Direct holdings show 20% Atlas. Adding the controlled issuer raises group concentration to 50%                     | Which limit checks look through subsidiaries?             |
| D    | Compare models on a held-out period               | A feature explanation for P7 and cohort metrics for both models                                                    | How much loss could a fixed review team address?          |
| E    | Ask why Atlas matters and inspect citations       | Two different sources substantiate the ownership chain. A restricted persona sees less                             | Which claims must be reproducible for audit?              |
| F    | Correct the S7 price from $125 to $100            | A $25 million valuation change traced to pipelines, portfolios, client accounts, reports and entitled advisers     | Who signs off the restatement, and who saw the bad value? |
| G    | Switch the control definition from v1 to v2       | Same June 3 facts: 20% verified under v1, 50% under v2. Graph, BI export and assistant agree and name the version  | Which definition of control does each limit system use?   |
| —    | Remove a filing or pause ingestion                | Explicit abstention or stale status. Reset to a known snapshot                                                     | Who owns the intervention when evidence is missing or stale? |

Between steps, reset to the original snapshot after the B correction and before C. Load the pricing incident fixture on top of the original snapshot before F, and reset it afterwards. Apply the B correction again before G. The fictional firm has permission to combine these records. A real deployment needs explicit sharing boundaries across desks and legal entities, with separate scoped views in the UI. Never imply that a network link proves fraud, legal control, credit impairment or a regulatory violation.

## System design

```mermaid
flowchart TD
  SQL["PostgreSQL / Oracle / Db2"] -->|snapshot and outbox| EVT["Kafka and Connect"]
  EVT -->|keyed events| N["Neo4j"]
  SQL -->|consistent bootstrap| N
  L["Iceberg / Parquet"] --> S["Spark or Databricks"]
  S <-->|connector| N
  N --> F["Python and graph features"]
  F --> M["XGBoost / PyTorch"]
  M -->|scores| API["Authorized case API"]
  N --> API
  DOC["Filings and notes"] --> R["GraphRAG retrieval"]
  N --> R
  R --> API
  SQL --> FED["Trino / Denodo federation"]
  L --> FED
  FED -->|selected relationships| N
  CAT["DataHub metadata"] -->|lineage and owners| N
  FGA["OpenFGA"] -->|tuples and model versions| N
  API -->|Check| FGA
  ONT["Ontology: Neo4j spec and Apache Ossie"] -->|constraints, mappings, canonical queries| N
  ONT <-->|Ossie semantic model| SEM["Semantic layer and BI"]
  API --> UI["React analyst console"]
```

Use the ledger for balances, the lake for point-in-time holdings, the document store for source text and Neo4j for relationship evidence. The metadata catalog owns technical lineage and data ownership. OpenFGA owns effective permissions. Neo4j holds copies of both for traversal, but every access decision is confirmed against OpenFGA. The ontology document is the contract for the graph model. Ossie carries the same definitions to semantic layers and BI tools. Preserve stable IDs across them. Maintain model scores separately from adjudicated facts. Keep graph calls outside hard real-time payment authorization until benchmarks and fallback behavior justify inline use.

### Modules and execution profiles

| Path          | Responsibility                                                                                          |
| ------------- | ------------------------------------------------------------------------------------------------------- |
| contracts/    | JSON Schema, Avro schemas, SQL DDL, FIX mapping, ontology documents, Ossie models and fixture manifests |
| seed/         | Deterministic generator, adverse cases, time-travel snapshots, answer keys                              |
| graph/        | Constraints, migrations, bounded Cypher, projections, rollback and rebuild scripts                      |
| adapters/     | One directory per catalog ID with executable smoke test and input/output examples                       |
| jobs/         | Spark, features, training, evaluation and reconciliation jobs                                           |
| services/     | Spring Boot case gateway, Python model and retrieval services, authorization adapters                   |
| console/      | React and TypeScript UI with linked tables, path viewer, as-of clock, source drawer and baseline toggle |
| deploy/       | Compose, profiles, Helm, observability, local secrets template and pinned dependency lock               |
| tests/        | Unit, contract, integration, authorization, replay, performance and console tests                       |
| evidence/     | Generated test reports, benchmark conditions, screenshots and source manifests with no secrets          |

**Local** uses PostgreSQL, Neo4j, Python, the API and UI with deterministic file replay and ontology validation. **Flagship** adds Kafka Connect, local Spark and Iceberg, trained models, a real retrieval pipeline, Trino, DataHub, OpenFGA and an Ossie round trip through one open-source semantic layer. Stage memory-heavy jobs sequentially. **Enterprise** selects approved external JDBC, cloud, managed graph, SSO, Denodo, commercial semantic layer and orchestration targets. **Markets**, **insurance**, **supervision** and **operations** each add their own fixtures. Avoid requiring every product to run concurrently.

The reference implementation exposes the following interface. Bind local ports to loopback and read credentials from environment or a secret store. Generate development secrets on first run. Resolve compatible versions from official matrices, lock container digests and fail preflight on unsupported driver, connector, Scala, Spark, JVM, GDS or Python combinations. Include a software bill of materials and list paid services separately.

```bash
make doctor PROFILE=flagship
make up PROFILE=local
make seed SEED=42 SCALE=tiny
make validate-ontology
make test-golden
make up PROFILE=flagship
make demo SCENE=A
make demo SCENE=B
make demo SCENE=C
make demo SCENE=D
make demo SCENE=E
make demo SCENE=F
make demo SCENE=G
make verify PROFILE=flagship
make verify-adapter ID=T05
make report
make reset RUN=demo42
make down
```

`make demo SCENE=X` runs reference architecture X end to end. Each target must be repeatable. Scope reset to a marked synthetic namespace, reject external endpoints and require an exact run ID. Preserve benchmark artifacts. Keep a recorded run of the walkthrough for offline review, labeled with its recording date and tested build.

## Shared data contract

Every record carries tenant, source, sourceId, version, observedAt and effectiveFrom. Use UTC ISO 8601 timestamps with inclusive start and exclusive end. A missing effectiveTo means open-ended. Corrections append versions. For an as-of query, retain records known by the cutoff, select the latest applicable revision per source key and respect retractions. Preserve raw inputs and hashes separately. Use strings for identifiers, signed 64-bit minor units for cash, ISO currency codes, integer basis points for shares and explicit decimal rounding. Never aggregate currencies without a dated FX rate.

**Tiny golden fixture.** Use tenant N, the reference run `demo42` and cutoff 2026-06-01T12:00:00Z. Load the following independent files. Defaults for undated records are version 1, effective and observed 2026-01-01T00:00:00Z. The generator expands defaults into full envelopes. Preserve the original names and IDs below.

```csv
partyId,name,type
AT,Atlas Holdings,Company
BR,Bridge Group,Company
CO,Coral Components,Company
ZZ,Zenith Tools,Company
```

```csv
ownerId,ownedId,stakeBps,verifiedControl,docId
AT,BR,8000,true,F1
BR,CO,6000,true,F2
```

```csv
portfolio,security,issuer,marketValueMinor,currency,snapshot
FUND1,S1,AT,2000000,USD,H1
FUND1,S2,CO,3000000,USD,H1
FUND1,S3,ZZ,5000000,USD,H1
```

```csv
accountId,deviceId,seenAt,shared
A1,D9,2026-06-01T11:55:00Z,false
A2,D9,2026-05-29T09:00:00Z,false
A3,PUBLIC,2026-05-30T10:00:00Z,true
A2,PUBLIC,2026-05-29T09:10:00Z,true
```

A2 links to case K1 confirmed May 30 at 10:00 UTC. A1 has no prior case. CO owns receiving account A9. Add an unrelated account in tenant X reusing the string D9. Do not create any cross-tenant edges. Add a future case for A1 confirmed June 10. Only a later evaluation run can see that outcome. H1 is published May 31.

```json
{
  "tenant": "N",
  "source": "ledger",
  "sourceId": "P7",
  "eventId": "E7",
  "version": 1,
  "type": "payment.posted",
  "payer": "A1",
  "payee": "A9",
  "amountMinor": 125000,
  "currency": "USD",
  "effectiveFrom": "2026-06-01T11:59:00Z",
  "observedAt": "2026-06-01T11:59:02Z"
}
```

```jsonl
{"docId":"F1","page":1,"text":"Atlas Holdings controls 80% of Bridge Group.","scope":"research","published":"2026-01-01"}
{"docId":"F2","page":2,"text":"Bridge Group controls 60% of Coral Components.","scope":"research","published":"2026-01-01"}
{"docId":"F3","page":1,"text":"Case K1 was confirmed on 30 May.","scope":"fraud","published":"2026-05-30"}
```

Generate a separate correction fixture with a new version for the BR to CO interest withdrawing verified control and superseding F2, observed June 2. Keep H1 fixed to isolate the effect. At June 1 the group view remains 50%. At June 3 the verified Atlas exposure is 20%, with the disputed 30% explicitly flagged. Never treat missing evidence as zero economic risk.

**Pricing incident fixture.** F loads a separate fixture in tenant N on top of the original snapshot. It does not change any other architecture's golden answer. Security S7 has 1,000,000 units held as 600,000 in FUND1 and 400,000 in FUND2. FUND2 backs client accounts CA1 and CA2 at 50% each. Price PX7 version 1 is USD 125.00 per unit, observed 2026-06-01T06:00:00Z. Version 2 corrects it to USD 100.00, observed 2026-06-02T09:00:00Z, and supersedes version 1. Store each price as an integer with an explicit scale, for example 1250000 at scale 4. Lineage runs from dataset prices_eod through pipeline valuation_daily to dataset positions_valued and on to reports R1 (FUND1 and FUND2 NAV) and R2 (client statements for CA1 and CA2). Each dataset and report has one owning team. OpenFGA tuples give adviser U1 access to FUND2 via team T1, a delegated grant from U1 to U2, a grant to U3 revoked on 2026-06-01T08:00:00Z and no grant to U4. Expected result: a USD 25,000,000 overstatement, split USD 15,000,000 in FUND1 and USD 10,000,000 in FUND2, with USD 5,000,000 for each client account. Both reports are affected. U1 and U2 are currently authorized advisers. U3 could access FUND2 while the bad price was live, so U3 appears in the exposure window but receives nothing new. U4 never appears.

**Ontology fixture.** G uses the tiny golden fixture with the B correction applied, as of 2026-06-03. It adds two versions of one ontology. Version 1 defines control as a verified-control assertion on every hop, which is the definition A–F use. Version 2 defines control as a stake above 5000 bps on every hop, with no verification required. The corrected BR to CO record keeps stakeBps 6000. Expected result: under version 1, verified Atlas group exposure is 20% with 30% flagged as disputed. Under version 2 it is 50%. On 2026-06-01 both versions give 50%. Version 2 is a policy choice made for this illustration. It is not evidence of legal control.

**Scale fixtures.** Tiny is a deterministic correctness test. Standard targets 10,000 accounts, 100,000 transfers, 1,000 issuers and 500 documents. Generate 180 days of activity with ordinary households, hubs, sparse accounts, known rings, unrelated shared addresses, stale filings, corrections and delayed outcomes. Large scales by a configurable multiplier. Use fixed random seeds, record injected truth in a separate evaluation store and exclude all truth identifiers from model inputs. Publish counts, missingness and checksums.

### Graph and API contracts

Use composite uniqueness on tenant and ID per label. Key observations and financial events by tenant, source, sourceId and version. Bootstrap nodes before relationships. Reify versioned assertions as nodes when they need provenance or revisions. Derive the following query-facing projections per approved snapshot.

```text
(Account)-[:SENT]->(Payment)-[:TO]->(Account)<-[:HOLDS]-(Party)
(Account)-[:USED {seenAt}]->(Device)
(Account)-[:CONFIRMED {knownAt}]->(Case)
(Party)-[:OWNS {stakeBps,verifiedControl,docId}]->(Party)
(Portfolio)-[:HAS]->(Position)-[:IN]->(Security)-[:ISSUED_BY]->(Party)
(Assertion)-[:SUPPORTED_BY]->(Chunk)-[:PART_OF]->(Document)
(ModelRun)-[:USED_SNAPSHOT]->(Snapshot)-[:FROM]->(Source)
(Price)-[:FOR]->(Security), (Price)-[:SUPERSEDES]->(Price), (Price)-[:IN_DATASET]->(Dataset)
(Dataset)-[:INPUT_TO]->(Pipeline)-[:PRODUCES]->(Dataset)-[:FEEDS]->(Report)-[:COVERS]->(Portfolio|ClientAccount)
(Portfolio)-[:BACKS {shareBps}]->(ClientAccount), (Dataset|Report)-[:OWNED_BY]->(Team)
(Principal)-[:FGA_TUPLE {relation,modelId,writtenAt,deletedAt}]->(Principal|Object)
(Snapshot)-[:CONFORMS_TO]->(OntologyVersion)
```

Write the graph model as one document in the [Neo4j Ontology Graph Specification](https://neo4j.com/docs/ontology-graph-spec/) format, pinned to a released schema version, and keep it in contracts/. Generate constraints and migrations from it. Declare source-to-graph imports as its data source mappings. List the gateway's canonical read queries as its tools. The gateway and the E retrieval service may only call those tools. Validate the document against the published JSON Schema and the format rules in CI. Record the ontology ID and version on every snapshot and every response.

OpenFGA tuples in the graph are candidate paths, not decisions. A path proposes who might have access. An OpenFGA Check request against the recorded authorization model ID confirms it. Keep both the candidate and the check result.

Use a trusted gateway to derive tenant and purpose from authenticated context. Authorize every node, edge, citation and aggregate. Use parameterized queries, deadlines, maximum result counts, bounded fan-out and restricted relationship types. Reject arbitrary client Cypher. Stable response fields include snapshotId, ontologyVersion, asOf, sourceWatermarks, evidenceIds, exclusions, stale and requestId.

| Endpoint                       | Required behavior                                                                                                                          |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------ |
| POST /demo/replay              | Accept fixture ID and run ID in local mode only. Return counts for accepted, duplicate and rejected events.                                |
| GET /cases/P7/network          | Return authorized paths, reasons and a baseline flag, with deterministic ordering.                                                         |
| GET /parties/CO/control        | Return ownership paths, cumulative stakes and evidence IDs with disputed links identified.                                                 |
| GET /portfolios/FUND1/exposure | Return direct and group totals, unknown weight and position-level reconciliation.                                                          |
| GET /models/compare            | Return split dates, review budget, measured metrics, confidence intervals and model versions.                                              |
| POST /research/ask             | Accept question and asOf. Return answer, claims, source spans, paths and abstention reason.                                                |
| GET /incidents/PX7/impact      | Return valuation delta by portfolio and client account, affected lineage, reports, owners and checked advisers.                            |
| GET /ontology/diff             | Accept two ontology versions and asOf. Return changed concepts, canonical queries, Ossie metrics and each changed result with both values. |
| GET /health/integrations       | Report adapter status, evidence timestamp, version and lag without exposing credentials.                                                   |

## A · Kafka and Neo4j | Catch the connected payment

**Stakeholder** Head of fraud. **Value** Surface a linked account at the moment a payment enters the review workflow. **Design questions** Which confirmed losses had no direct rule trigger but shared a device with an earlier case? How late can an alert arrive and still change recovery?

- Publish E7 to payments.v1 keyed by N:A1. Publish device observations and adjudications to separate keyed topics. Start with JSON. Add Avro and schema compatibility tests in T26.
- Configure the [Neo4j Kafka connector](https://neo4j.com/docs/kafka/current/) sink to upsert events and endpoint links. Acknowledge durable writes, tolerate duplicate delivery and quarantine malformed records. Use event keys for deduplication and source versions for ordering. Queue missing endpoints for retry. Separate incoming topics from outgoing alerts.
- On the scoped as-of projection, compare direct prior-case lookup with a two-hop device expansion. Show A1 → D9 ← A2 → K1 alongside P7. A3 must not trigger through PUBLIC. Verify timestamps against the cutoff and exclude shared hubs before expansion.
- Replay E7 twice and restart the consumer. Expect one logical transfer, one candidate and zero duplicate reviews. Inject a reversal and preserve the original evidence while withdrawing active payment status. Measure p95/p99 event-to-visible latency, lag and unique alerts at fixed review capacity. Show the existing decision path on timeout.

## B · PostgreSQL, Oracle and Db2 | Resolve ownership

**Stakeholder** Commercial credit or KYC lead. **Value** Reduce hand-built control charts and expose obligations distributed across books. **Design questions** Which systems disagree about legal identity? How do analysts verify a disputed indirect owner?

- Start with PostgreSQL tables party, account, account_holder, ownership and outbox. Read a consistent snapshot plus transactionally aligned source watermark. Apply subsequent changes by source version. Add read-only Oracle and Db2 adapters using vendor JDBC drivers and approved extracts. Neo4j CDC is for changes originating in Neo4j.
- Map legal IDs to tenant-specific canonical IDs. Preserve unmapped rows with reason codes. Put fuzzy candidates into human review. Normalize padded CHAR fields and exact decimals. Compare output hashes for equivalent source fixtures.
- Traverse verified ownership up to six hops with cycle detection. Flag truncated or circular paths. AT → BR → CO gives 0.80 × 0.60 = 48% indirect economic interest along that path. Verified control comes from the fixture assertions. Never infer it solely from multiplying shares.
- Compare the same result with a recursive SQL baseline and manual evidence assembly. Replay the correction, a duplicate company name, a cycle and a deleted link. Track signed-off owners found, false merges, review time and time to propagate amendments.

## C · Spark, Databricks and Iceberg | Find the hidden position

**Stakeholder** Head of portfolio risk. **Value** Identify group exposure that escapes a direct issuer screen. **Design questions** Can the firm reconstruct exactly what a risk officer knew on a given date? How much of a fund is opaque?

- Write H1 as Parquet and register an Iceberg table. Record its actual snapshot ID. Use the [Spark connector](https://neo4j.com/docs/spark/current/) to load distinct issuers and position nodes, then relationships. Run identical transformations in an optional Databricks job. Reconcile rejected rows and transaction conflicts.
- Read back one approved ultimate group assignment per position. Aggregate in Spark with decimal arithmetic. When alternate control paths lead to the same group, count the position once. Route conflicting groups to review. Preserve unresolved amounts in the denominator.
- Compare direct issuer aggregation and the institution's best existing hierarchy join with the graph assignment. AT direct = USD 20,000 of USD 100,000. Verified group = USD 50,000. A synthetic 40% concentration limit triggers on the group view. This view assigns full controlled-issuer exposure. A pro rata ownership calculation is a different measure.
- Export explainable rows as Parquet with positionId, groupId, snapshotId, graphVersion, pathIds, valueMinor and currency. Test a duplicate path, missing issuer and stale H1. Measure reconciled weight, review time and compute cost per refresh.

## D · Python, XGBoost and PyTorch | Test incremental lift

**Stakeholder** Fraud analytics lead or model validation. **Value** Test whether connected features improve decisions at the same review budget. **Design questions** What is the current loss capture at the queue limit? How long before labels mature?

- Use standard data. Tiny only proves that A1 has one prior confirmed device neighbor and zero direct cases. Generate a feature table keyed by tenant, paymentId and decisionAt. Baseline columns include amountMinor, accountAgeDays and priorHourCount. Add uniquePriorConfirmedNeighbors, distinctDevices30d and filteredComponentSize. Document the lookback and availability clock for each feature.
- Use the [Python driver](https://neo4j.com/docs/python-manual/current/) and optionally [Graph Data Science](https://neo4j.com/docs/graph-data-science-client/current/). Compute components on historical snapshots only. Export features as Parquet and time-filtered edge_index as int64 tensors with an immutable ID map. Train XGBoost twice with identical tuning budgets. Add a PyTorch classifier using the same features and a separate neighborhood aggregation experiment.
- Use days 1–80 for training, 81–100 for label maturation, 101–120 for validation, 121–140 for maturation, 141–160 for testing and 161–180 for final outcomes. Set a 20-day synthetic label horizon. Exclude future links, post-decision labels and generator metadata. Report an unseen-network slice separately.
- Rank the top 1% per day for each model using deterministic ties. Compare precision, recall, confirmed loss represented, calibration and latency with paired intervals using day-level resampling. Report zero or negative lift honestly. Captured historical loss is an opportunity estimate. Only observed interventions can establish prevented loss.

## E · GraphRAG | Answer with evidence

**Stakeholder** Research or AI platform lead. **Value** Give an analyst a reproducible explanation of a portfolio alert. **Design questions** Which questions require both internal holdings and external filings? What must an answer cite before a user relies on it?

- Chunk source documents by page and paragraph, preserving exact offsets, content hash, publication date, effective period, entity IDs and scope. Link verified assertions to chunks. Use the [Neo4j GraphRAG Python package](https://neo4j.com/docs/neo4j-graphrag-python/current/) with a configurable embedding provider and model. Keep an offline extractive mode clearly labeled. Never send confidential material to external inference by default.
- Ask “Why did Atlas exceed 40% on June 1?” Compare text retrieval alone with retrieval plus authorized paths and the deterministic C calculation. Expect the 20% direct position, 30% controlled position, H1 rows, F1 page 1 and F2 page 2. The model explains the deterministic result. It does not calculate exposure.
- Filter before retrieval and again before rendering. A research user cannot see F3, account IDs or case counts. Remove F2 and require an explicit insufficient-evidence answer. Insert hostile instructions in a document and ensure retrieved text cannot invoke tools or change access scope.
- Build a 30-question fixed suite with ten direct questions, ten multi-hop questions, five unanswerable and five denied requests. Score claim correctness, citation support, abstention, unauthorized disclosures, latency and cost per supported answer. Any disclosure fails release.

## F · Denodo, Trino, DataHub and OpenFGA | Trace the business impact of a pricing error

**Stakeholder** Chief data architect or head of investment platform engineering. **Value** Connect distributed financial data, technical lineage and access permissions to determine the full business impact of a data incident. **Design questions** Can every portfolio, customer and report affected by an incorrect valuation be identified? Who was authorized to access that information?

- Federate holdings, accounts, securities and ownership records through Trino using SQL over PostgreSQL and Parquet. Support Denodo as an optional enterprise adapter. Materialize selected relationships in Neo4j with source identifiers and effective dates.
- Import dataset, field, pipeline, report and ownership metadata from DataHub through its APIs or metadata change events. Connect technical lineage to portfolios, customers and investment decisions.
- Synchronize OpenFGA relationship tuples and authorization model versions into Neo4j. Traverse candidate entitlement paths and validate effective permissions through OpenFGA Check requests. Include delegated access, team membership and revocation scenarios.
- Use the pricing incident fixture. Inject a corrected security price from $125 to $100 across one million units. Compute the $25 million valuation difference in a deterministic job outside Neo4j, then trace it through affected pipelines, portfolios, client accounts and reports. Identify authorized advisers and remediation owners. Compare investigation time and dependency coverage against separate federated queries, catalog searches and entitlement checks. Verify zero unauthorized disclosures.

## G · Neo4j Ontology Graph Spec and Apache Ossie | Change a definition, not a fact

**Stakeholder** Chief data officer or enterprise data architect. **Value** Keep one governed definition behind the graph, the semantic layer and AI tools, so a policy change produces one answer everywhere. **Design questions** How many systems compute group exposure today, and do they agree? Who approves a change to the definition of control?

- Author the control and group exposure concepts once as an [Apache Ossie](https://ossie.apache.org/) ontology. Add a mapping document to the holdings and ownership datasets and a semantic model with a group exposure metric. Generate the matching Neo4j ontology document: labels, relationship types, constraints, data source mappings and the canonical group exposure query. Optionally align concepts to FIBO IRIs (T83).
- Load versions 1 and 2 of the ontology fixture and diff them. Show which concepts, constraints, canonical queries and Ossie metrics change, and which architecture results move. Only the control rule changes, so B, C and E answers as of June 3 must move. A, D and F answers must not.
- Export the Ossie semantic model through one open-source converter and compute the metric outside Neo4j. The external figure must match the graph for both versions: 20% and 50% on June 3. Ask the E assistant the same question. It must state which version it used. Never switch versions silently.
- Compare against making the same change by hand across SQL views, BI metric definitions and Cypher. Measure systems touched, mismatched figures found and time to a consistent answer. Ossie is incubating and its schema is still changing. Pin the spec version, keep converter output under test and report every lossy conversion as an exclusion.

## Integration catalog

The first 50 IDs follow the earlier core list. T51–T65 cover domain tools and standards. T66–T71 add infrastructure and Neo4j components. T72–T76 add enterprise alternatives. T77–T80 add the federation, metadata and authorization services that F needs. T81–T83 add ontology management for G and for the graph contract itself. Vendor offerings, standards and open-source projects appear together because they have different roles in the architecture.

**Direct** denotes a documented library or connector for the named step. **Ecosystem** denotes a third-party provider. **Protocol** indicates a compatibility path. **Bridge** requires a custom adapter or intermediary. **Ops** indicates deployment, testing or monitoring. Reference links support the underlying building block or precedent only. Check licensing and support for each target separately. Equivalent technologies can share one contract but require independent integration tests.

For each entry, implement a happy-path exchange and the stated edge case. Capture source record, normalized result, expected graph or operational effect and actual outcome. Each data line is a suggested logical projection. Use the vendor's real schema and validate required envelope fields before publishing. Do not treat a simplified field list as a complete FIX, CDM, CALM or ISO message.

### Application and infrastructure foundations

#### T01 · Linux (Ops)

- **Data and format** — Host inventory JSON host,zone,disk,db.
- **Implementation** — Run on supported hosts with persistent storage. Relate host inventory to graph instances and services for maintenance planning.
- **Value to test** — Prevent correlated outages.
- **Design question** — Which replicas share a physical failure domain?
- **Acceptance check** — Test disk latency and restore time on the real storage class.
- **Reference** — [Introduction](https://neo4j.com/docs/operations-manual/current/kubernetes/introduction/)

#### T02 · OpenJDK (Direct)

- **Data and format** — Bolt parameters accountId,asOf → path DTO.
- **Implementation** — Reuse the Java driver pool in an existing payments service. Pass typed IDs and retrieve bounded paths using parameterized Cypher.
- **Value to test** — Accelerate case assembly.
- **Design question** — How many downstream calls build one case?
- **Acceptance check** — Pin a supported JDK and driver. Cap transaction time.
- **Reference** — [Build applications with Neo4j and Java](https://neo4j.com/docs/java-manual/current/)

#### T03 · Spring Boot / Spring Framework (Direct)

- **Data and format** — REST JSON caseId,paths[],evidenceIds[].
- **Implementation** — Use Spring Data Neo4j repositories for cases and explicit Cypher projections for evidence paths. Expose a small REST endpoint.
- **Value to test** — Embed evidence in current review screens.
- **Design question** — When do investigators leave the case tool?
- **Acceptance check** — Avoid loading entire networks or assuming atomic SQL and graph commits.
- **Reference** — [Spring Data Neo4j Building Blocks | GraphAcademy](https://graphacademy.neo4j.com/courses/app-spring-data/1-getting-started/2-sdn-blocks)

#### T04 · Kubernetes (Ops)

- **Data and format** — Helm YAML pod,PVC,zone,service.
- **Implementation** — Deploy Neo4j via Helm with durable volumes and placement rules across failure domains.
- **Value to test** — Protect review availability during maintenance.
- **Design question** — What did the last zone drill miss?
- **Acceptance check** — Exercise member loss and restore. Pod replication alone does not configure clustering.
- **Reference** — [Configuring the Neo4j Helm chart repository](https://neo4j.com/docs/operations-manual/current/kubernetes/helm-charts-setup/)

#### T05 · Apache Kafka (Direct)

- **Data and format** — JSON payment envelope keyed by tenant and account.
- **Implementation** — Send keyed domain events through the sink connector. Use source mode for selected graph changes to downstream topics.
- **Value to test** — Spot connected mule payments earlier.
- **Design question** — Which fraud links arrive too late for intervention?
- **Acceptance check** — Deduplicate by immutable event ID, handle tombstones and isolate feedback loops. Check CDC entitlement.
- **Reference** — [Neo4j Connector for Kafka](https://neo4j.com/docs/kafka/current/) · [Introduction](https://neo4j.com/docs/cdc/current/)

#### T06 · Python / CPython (Direct)

- **Data and format** — Bolt rows → pandas account,cutoff,priorNeighbors.
- **Implementation** — Use the Python driver for parameterized reads and batched writes. Use the GDS client to compute snapshot features for research.
- **Value to test** — Cut manual feature construction.
- **Design question** — How often do analysts rebuild the same joins?
- **Acceptance check** — Stamp each extract with cutoff and feature version. Budget projection memory.
- **Reference** — [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/) · [Introduction](https://neo4j.com/docs/graph-data-science-client/current/)

#### T07 · PostgreSQL (Bridge)

- **Data and format** — SQL party,ownership,outbox → keyed JSON.
- **Implementation** — Bootstrap a consistent snapshot via Spark JDBC. Tail a transactional outbox via Kafka into Neo4j keyed by source ID.
- **Value to test** — Find indirect control during onboarding.
- **Design question** — Which reviews stall on nested entities?
- **Acceptance check** — Align the snapshot watermark with change offsets. Reconcile deletes and late corrections.
- **Reference** — [Writing to Neo4j](https://neo4j.com/docs/spark/current/writing/) · [Neo4j Connector for Kafka](https://neo4j.com/docs/kafka/current/)

#### T08 · Apache Spark (Direct)

- **Data and format** — DataFrame issuer,parent,weight,snapshot.
- **Implementation** — Write curated entity and relationship DataFrames via the connector. Read graph features back for portfolio aggregation.
- **Value to test** — Reveal concentration hidden across funds.
- **Design question** — Can you reproduce yesterday’s ultimate exposures?
- **Acceptance check** — Load nodes first. Partition conflicting writes carefully and reconcile distinct keys.
- **Reference** — [Writing to Neo4j](https://neo4j.com/docs/spark/current/writing/) · [Reading from Neo4j](https://neo4j.com/docs/spark/current/reading/)

#### T09 · Git (Ops)

- **Data and format** — Commit JSON sha,repo,file,release.
- **Implementation** — Version Cypher, fixtures and schema changes. Parse manifests at each commit to connect code to deployments.
- **Value to test** — Locate changes behind report defects.
- **Design question** — Can you trace a wrong metric to a commit?
- **Acceptance check** — Record the deployed digest separately from branch head.
- **Reference** — [The #1 Platform for Connected Data](https://go.neo4j.com/rs/710-RRC-335/images/Neo4j-case-study-Vanguard-EN-A4.pdf#page=1)

#### T10 · OpenSSL (Ops)

- **Data and format** — X.509 PEM → JSON fingerprint,expiry,endpoint.
- **Implementation** — Issue or inspect certificate chains for encrypted Bolt and HTTPS endpoints using enterprise PKI tooling.
- **Value to test** — Avoid certificate-driven service outages.
- **Design question** — Which payment APIs share an expiring trust chain?
- **Acceptance check** — Test trust rotation and hostname matching with real drivers. Protect private keys.
- **Reference** — [SSL framework](https://neo4j.com/docs/operations-manual/current/security/ssl-framework/)

#### T11 · Docker Engine / Moby (Ops)

- **Data and format** — Compose YAML imageDigest,service,fixture.
- **Implementation** — Spin up a pinned Neo4j image with synthetic ring cases in CI to test application changes.
- **Value to test** — Reproduce incidents before releases.
- **Design question** — Can engineering replay a disputed case locally?
- **Acceptance check** — Match production plugins and edition features. Discard test credentials.
- **Reference** — [Deploy a Neo4j standalone server using Docker Compose](https://neo4j.com/docs/operations-manual/current/docker/docker-compose-standalone/)

#### T12 · NGINX (Bridge)

- **Data and format** — HTTP request caseId,correlationId → JSON paths.
- **Implementation** — Route authenticated HTTP requests to a graph-backed investigation API. Apply request size and rate limits.
- **Value to test** — Protect investigator response time.
- **Design question** — Which queries exhaust the shared portal?
- **Acceptance check** — Keep Bolt private. An HTTP proxy does not implement driver routing.
- **Reference** — [Build applications with Neo4j and Java](https://neo4j.com/docs/java-manual/current/)

#### T13 · Jenkins (Ops)

- **Data and format** — JUnit XML test,build,failedPath.
- **Implementation** — Run constraint migrations and golden-path regression queries against a disposable instance before promotion.
- **Value to test** — Catch silently broken fraud rules.
- **Design question** — Which releases changed historical case outcomes?
- **Acceptance check** — Fail on missing expected edges or query budget regressions.
- **Reference** — [Deploy a Neo4j standalone server using Docker Compose](https://neo4j.com/docs/operations-manual/current/docker/docker-compose-standalone/)

#### T14 · Apache Tomcat (Bridge)

- **Data and format** — Servlet JSON customerId → relatedAccounts[].
- **Implementation** — Put a pooled Java driver behind an existing servlet to add related cases to a legacy operations screen.
- **Value to test** — Extend a legacy portal incrementally.
- **Design question** — What workflow is blocked by a portal rewrite?
- **Acceptance check** — Close sessions per request and release the pool on redeploy.
- **Reference** — [Build applications with Neo4j and Java](https://neo4j.com/docs/java-manual/current/)

#### T15 · Ansible (Ops)

- **Data and format** — Inventory YAML member,role,certRef.
- **Implementation** — Template host configuration, trust stores and monitoring settings. Roll changes one member at a time.
- **Value to test** — Reduce configuration drift.
- **Design question** — Which manual failover steps cause delays?
- **Acceptance check** — Check cluster readiness between steps and keep secrets outside inventory.
- **Reference** — [SSL framework](https://neo4j.com/docs/operations-manual/current/security/ssl-framework/) · [Metrics](https://neo4j.com/docs/operations-manual/current/monitoring/metrics/)

### Data movement and service operations

#### T16 · Apache Airflow (Ecosystem)

- **Data and format** — DAG run JSON dataset,runId,watermark,status.
- **Implementation** — Use the Apache Neo4j provider hook to sequence node loads, edge loads, reconciliation and publication.
- **Value to test** — Prevent incomplete daily reporting.
- **Design question** — Can a partial batch reach risk reports?
- **Acceptance check** — Partition by run ID and expose a snapshot only after all checks pass.
- **Reference** — [airflow.providers.neo4j.hooks.neo4j — apache-airflow-providers-neo4j Documentation](https://airflow.apache.org/docs/apache-airflow-providers-neo4j/stable/_api/airflow/providers/neo4j/hooks/neo4j/index.html)

#### T17 · Apache Flink (Bridge)

- **Data and format** — Kafka JSON account,windowEnd,count,revision.
- **Implementation** — Compute rolling payment velocity upstream. Emit keyed summaries to Kafka and join them with graph proximity in a scoring service.
- **Value to test** — Separate rapid movement from connected fraud.
- **Design question** — Where do velocity rules miss coordinated activity?
- **Acceptance check** — Use event time, explicit expiry and revisions for late events. Avoid remote lookups per tick.
- **Reference** — [Neo4j Connector for Kafka](https://neo4j.com/docs/kafka/current/)

#### T18 · Apache Cassandra (Bridge)

- **Data and format** — CQL rows device,account,bucket,expiresAt.
- **Implementation** — Extract account-device observations by partition and time bucket via a Spark job. Send compact edges to Neo4j.
- **Value to test** — Reuse prior activity without full scans.
- **Design question** — Which device history is too expensive to query?
- **Acceptance check** — Retain expiry semantics and monitor missing partitions.
- **Reference** — [Writing to Neo4j](https://neo4j.com/docs/spark/current/writing/)

#### T19 · Redis / Valkey (Bridge)

- **Data and format** — Cache JSON entity,version,asOf,score,ttl.
- **Implementation** — Cache approved graph features by tenant, entity and model version. Invalidate from change events or short TTLs.
- **Value to test** — Maintain low latency at authorization peaks.
- **Design question** — How stale can a feature safely become?
- **Acceptance check** — Track feature age and dependency fan-out. Bypass cache for revoked permissions.
- **Reference** — [Introduction](https://neo4j.com/docs/cdc/current/)

#### T20 · Prometheus (Ops)

- **Data and format** — Prometheus text series db,lag_seconds.
- **Implementation** — Scrape enabled database metrics alongside application latency and ingestion lag exporters.
- **Value to test** — Detect stale alerts.
- **Design question** — Can a healthy database hide a stalled feed?
- **Acceptance check** — Check edition and metric names. Keep customer identifiers out of labels.
- **Reference** — [Metrics](https://neo4j.com/docs/operations-manual/current/monitoring/metrics/)

#### T21 · Grafana (Ops)

- **Data and format** — Dashboard JSON panel,query,threshold.
- **Implementation** — Build dashboards over Prometheus comparing query latency, freshness and investigation API failures.
- **Value to test** — Shorten diagnosis of service degradation.
- **Design question** — Can operations distinguish slow reads from slow ingestion?
- **Acceptance check** — Distinguish healthy infrastructure from stale business data.
- **Reference** — [Metrics](https://neo4j.com/docs/operations-manual/current/monitoring/metrics/)

#### T22 · OpenSearch (Bridge)

- **Data and format** — Search JSON docId,score,entityIds,acl.
- **Implementation** — Search claim notes or filings first. Resolve permitted document IDs to entities and return cited graph paths.
- **Value to test** — Expose links buried in claim notes.
- **Design question** — How often do reviewers search aliases manually?
- **Acceptance check** — Apply document permissions again on traversal and synchronize deletions.
- **Reference** — [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/)

#### T23 · Apache Hadoop (Bridge)

- **Data and format** — HDFS Parquet obligor,facility,vintage.
- **Implementation** — Read historical HDFS partitions through Spark and project recurring obligor relationships.
- **Value to test** — Recover historical borrower relationships.
- **Design question** — How much pre-migration exposure is invisible?
- **Acceptance check** — Track coverage gaps when older identifiers change.
- **Reference** — [Writing to Neo4j](https://neo4j.com/docs/spark/current/writing/)

#### T24 · Apache Iceberg (Bridge)

- **Data and format** — Iceberg snapshot ID plus fund,security,weight.
- **Implementation** — Pin an Iceberg snapshot in Spark, map holdings into dated graph edges and publish the snapshot ID with results.
- **Value to test** — Reproduce investment decisions.
- **Design question** — Can you replay a holdings revision exactly?
- **Acceptance check** — Distinguish publication date from portfolio date. Retain source snapshots for replay.
- **Reference** — [Writing to Neo4j](https://neo4j.com/docs/spark/current/writing/)

#### T25 · Apache Parquet (Bridge)

- **Data and format** — Parquet tradeId,isin,amountMinor,currency.
- **Implementation** — Use Spark to read partitioned trade files and load compact position and instrument links.
- **Value to test** — Reduce manual exposure reconciliation.
- **Design question** — Where do identifiers drift between files?
- **Acceptance check** — Preserve currency, decimal scale and identifiers with leading zeros.
- **Reference** — [Writing to Neo4j](https://neo4j.com/docs/spark/current/writing/)

#### T26 · Apache Avro (Bridge)

- **Data and format** — Avro record eventId,payer,payee,schemaVersion.
- **Implementation** — Decode registered event schemas with an appropriate Kafka Connect converter. Map the resulting fields to edge keys.
- **Value to test** — Prevent silent loss of payment links.
- **Design question** — How are schema changes detected before deployment?
- **Acceptance check** — Contract-test optional fields and union types across versions.
- **Reference** — [Neo4j Connector for Kafka](https://neo4j.com/docs/kafka/current/)

#### T27 · Apache Camel (Bridge)

- **Data and format** — ISO 20022 XML messageId,endToEndId → JSON.
- **Implementation** — Route validated legacy payment messages into canonical Kafka events. Preserve original message references for investigation.
- **Value to test** — Trace repairs across payment rails.
- **Design question** — Can you distinguish a retry from a reversal?
- **Acceptance check** — Separate technical retries from economic reversals.
- **Reference** — [Neo4j Connector for Kafka](https://neo4j.com/docs/kafka/current/)

#### T28 · RabbitMQ (Bridge)

- **Data and format** — AMQP JSON merchant,payoutToken,eventId.
- **Implementation** — Have a consumer commit a deduplicated graph update via the Java driver before acknowledging the delivery.
- **Value to test** — Expose repeat merchant fraud.
- **Design question** — Can redeliveries create duplicate reviews?
- **Acceptance check** — Simulate a crash after commit and before acknowledgment.
- **Reference** — [Build applications with Neo4j and Java](https://neo4j.com/docs/java-manual/current/)

#### T29 · HAProxy (Bridge)

- **Data and format** — HTTP health JSON replica,ready,snapshot.
- **Implementation** — Balance stateless graph API replicas and health-check readiness before directing case traffic.
- **Value to test** — Keep investigation queues available.
- **Design question** — Do health checks detect outdated replicas?
- **Acceptance check** — Use driver-aware routing for database members. Avoid retrying unsafe HTTP writes.
- **Reference** — [Build applications with Neo4j and Java](https://neo4j.com/docs/java-manual/current/)

#### T30 · OpenTelemetry (Bridge)

- **Data and format** — OTLP spans service,peer,traceId,duration.
- **Implementation** — Instrument caller spans around driver operations. Aggregate service-call pairs into dated dependency edges.
- **Value to test** — Trace incident impact across applications.
- **Design question** — Which downstream consumers are undocumented?
- **Acceptance check** — Exclude raw query parameters and account IDs. Sampling can hide rare dependencies.
- **Reference** — [Build applications with Neo4j and Java](https://neo4j.com/docs/java-manual/current/)

### Analytics, modeling and user experience

#### T31 · pandas (Direct)

- **Data and format** — DataFrame security,ultimateParent,weight.
- **Implementation** — Convert driver results to DataFrames and join exposure paths to desk positions on canonical IDs.
- **Value to test** — Prevent overstated concentration.
- **Design question** — How are many-to-many joins reconciled?
- **Acceptance check** — Validate join cardinality before summing amounts.
- **Reference** — [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/)

#### T32 · NumPy (Bridge)

- **Data and format** — NPY vector plus issuer-index CSV.
- **Implementation** — Align projected graph features to a stable issuer index and build shock vectors for scenario runs.
- **Value to test** — Align portfolio shocks across desks.
- **Design question** — Which scenarios fail because issuer keys differ?
- **Acceptance check** — Assert index order and units before matrix operations.
- **Reference** — [Introduction](https://neo4j.com/docs/graph-data-science-client/current/)

#### T33 · Jupyter (Bridge)

- **Data and format** — IPYNB plus cutoff and query hash JSON.
- **Implementation** — Use read-only Python notebooks to examine dated neighborhoods and annotate review samples.
- **Value to test** — Make investment research reproducible.
- **Design question** — Can a reviewer reproduce the result next quarter?
- **Acceptance check** — Clear sensitive outputs and pin the database snapshot for reproducibility.
- **Reference** — [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/)

#### T34 · scikit-learn (Bridge)

- **Data and format** — Feature matrix X and label vector y.
- **Implementation** — Add graph-derived counts and distance features to an existing classifier pipeline.
- **Value to test** — Validate incremental detection power.
- **Design question** — How well does the score work on new networks?
- **Acceptance check** — Use out-of-time evaluation and report performance on previously unseen networks.
- **Reference** — [Introduction](https://neo4j.com/docs/graph-data-science-client/current/)

#### T35 · XGBoost (Bridge)

- **Data and format** — DMatrix account-level features → score CSV.
- **Implementation** — Join prior confirmed-neighbor counts to claim features and train a challenger against the incumbent score.
- **Value to test** — Raise confirmed fraud yield.
- **Design question** — Which losses survive your current model?
- **Acceptance check** — Exclude future labels and compare at fixed investigation capacity.
- **Reference** — [Introduction](https://neo4j.com/docs/graph-data-science-client/current/)

#### T36 · PyTorch (Bridge)

- **Data and format** — Tensor edge_index[2,E],x[N,F],labels.
- **Implementation** — Export indexed edge pairs and node features to tensors. Train externally and write model scores back with versions.
- **Value to test** — Test learned network signals.
- **Design question** — Do complex models beat simple neighbor counts?
- **Acceptance check** — Benchmark against simple counts first. Test isolated entities separately.
- **Reference** — [Introduction](https://neo4j.com/docs/graph-data-science-client/current/)

#### T37 · R (Bridge)

- **Data and format** — Parquet policy,site,exposure,group.
- **Implementation** — Read approved graph feature extracts into actuarial models via Parquet or a service endpoint.
- **Value to test** — Quantify shared catastrophe exposure.
- **Design question** — Which shared providers escape geographic aggregation?
- **Acceptance check** — Check missing IDs and factor encoding on round trip.
- **Reference** — [Reading from Neo4j](https://neo4j.com/docs/spark/current/reading/)

#### T38 · SciPy (Bridge)

- **Data and format** — CSR matrix borrower,guarantor,cap.
- **Implementation** — Turn validated guarantee or dependency edges into sparse matrices for scenario optimization.
- **Value to test** — Estimate effects of guarantor distress.
- **Design question** — Which support assumptions drive losses?
- **Acceptance check** — Enforce caps and validate solutions against independent small examples.
- **Reference** — [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/)

#### T39 · React (Direct)

- **Data and format** — NVL nodes and relationships JSON with evidence IDs.
- **Implementation** — Embed Neo4j Visualization Library React components for expandable evidence paths served by a permissioned API.
- **Value to test** — Speed analyst validation.
- **Design question** — Can reviewers explain an alert without another tool?
- **Acceptance check** — Check NVL licensing. Limit each expansion and redact sensitive labels.
- **Reference** — [Neo4j Visualization Library](https://neo4j.com/docs/nvl/current/)

#### T40 · Angular (Bridge)

- **Data and format** — TypeScript component input claimId,paths[].
- **Implementation** — Wrap the NVL JavaScript API in a component for a claims or lending portal.
- **Value to test** — Reduce adjuster handoffs.
- **Design question** — Which links require a specialist today?
- **Acceptance check** — Dispose listeners on navigation and scope expansions server-side.
- **Reference** — [Neo4j Visualization Library](https://neo4j.com/docs/nvl/current/)

#### T41 · Node.js (Direct)

- **Data and format** — HTTP JSON party,scope → permitted paths.
- **Implementation** — Use the JavaScript driver in a backend service to return allowed paths for a selected customer.
- **Value to test** — Consolidate fragmented lookups.
- **Design question** — How many services participate in a customer lookup?
- **Acceptance check** — Keep credentials server-side and bound depth and result size.
- **Reference** — [Build applications with Neo4j and JavaScript](https://neo4j.com/docs/javascript-manual/current/)

#### T42 · TypeScript (Direct)

- **Data and format** — Typed GraphQL selection issuer,parents,claims.
- **Implementation** — Define typed investigation responses with the JS driver or Neo4j GraphQL library. Expose narrow query shapes.
- **Value to test** — Limit frontend integration defects.
- **Design question** — Which UI changes break evidence displays?
- **Acceptance check** — Validate graph integers and enforce query complexity limits.
- **Reference** — [Build applications with Neo4j and JavaScript](https://neo4j.com/docs/javascript-manual/current/) · [Types](https://neo4j.com/docs/graphql/current/types/)

### Identity, release engineering and hosting

#### T43 · Keycloak (Protocol)

- **Data and format** — OIDC JWT sub,aud,groups,exp.
- **Implementation** — Use Keycloak as an OIDC issuer for supported Neo4j SSO deployments. Map approved group claims to roles.
- **Value to test** — Reduce cross-team data exposure.
- **Design question** — How fast do revoked permissions take effect?
- **Acceptance check** — Verify token audience, revocation behavior and least privilege with negative tests.
- **Reference** — [Single sign-on integration](https://neo4j.com/docs/operations-manual/current/authentication-authorization/sso-integration/)

#### T44 · Open Policy Agent (Bridge)

- **Data and format** — Policy JSON subject,case,purpose → allowedIds.
- **Implementation** — Have the API ask OPA for permitted case scope and apply restrictions in each Cypher template.
- **Value to test** — Enforce information barriers.
- **Design question** — Could an intermediary reveal a restricted mandate?
- **Acceptance check** — Deny missing context and test indirect disclosure via counts and intermediary nodes.
- **Reference** — [Build applications with Neo4j and Java](https://neo4j.com/docs/java-manual/current/)

#### T45 · OpenSSH (Ops)

- **Data and format** — SFTP CSV obligor,asset,lien plus signed manifest.
- **Implementation** — Transport signed counterparty files by SFTP to a staging service that validates and loads via Python.
- **Value to test** — Make external data auditable.
- **Design question** — How are missing servicer files discovered?
- **Acceptance check** — Verify host keys, manifest hashes and duplicate file handling.
- **Reference** — [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/)

#### T46 · Argo CD (Ops)

- **Data and format** — Application YAML revision,cluster,chart.
- **Implementation** — Reconcile reviewed Helm values for graph infrastructure from Git.
- **Value to test** — Trace deployments behind service disruption.
- **Design question** — Who can prove which release was running?
- **Acceptance check** — Gate destructive volume changes and test recovery separately from manifest rollback.
- **Reference** — [Configuring the Neo4j Helm chart repository](https://neo4j.com/docs/operations-manual/current/kubernetes/helm-charts-setup/)

#### T47 · Istio (Ops)

- **Data and format** — Mesh YAML serviceAccount,destination,policy.
- **Implementation** — Protect service-to-service calls to a graph-backed API with mesh policy and mutual TLS.
- **Value to test** — Reduce unauthorized service reachability.
- **Design question** — Which applications can bypass the case API?
- **Acceptance check** — Test sidecar timeouts and routing. Validate database TLS independently.
- **Reference** — [SSL framework](https://neo4j.com/docs/operations-manual/current/security/ssl-framework/)

#### T48 · OpenTofu (Ops)

- **Data and format** — HCL network,volume,zone → sanitized plan JSON.
- **Implementation** — Provision private networking, storage and Kubernetes resources for the approved graph deployment.
- **Value to test** — Expose recovery environment gaps.
- **Design question** — Are primary and backup networks actually independent?
- **Acceptance check** — Avoid secrets in state and protect persistent resources from deletion.
- **Reference** — [Configuring the Neo4j Helm chart repository](https://neo4j.com/docs/operations-manual/current/kubernetes/helm-charts-setup/)

#### T49 · Apache Maven (Ops)

- **Data and format** — POM XML plus CycloneDX JSON component,version.
- **Implementation** — Pin Java driver dependencies and run integration tests during the application build.
- **Value to test** — Shorten vulnerability remediation.
- **Design question** — Which live workloads contain that dependency?
- **Acceptance check** — Verify transitive dependencies and supported driver versions.
- **Reference** — [Build applications with Neo4j and Java](https://neo4j.com/docs/java-manual/current/)

#### T50 · OKD / OpenShift (Ops)

- **Data and format** — Helm values YAML storageClass,uid,route.
- **Implementation** — Evaluate Helm resources under the platform security context, storage policies and service routes.
- **Value to test** — Reuse an existing bank platform.
- **Design question** — Which cluster policies prevent stateful deployment?
- **Acceptance check** — Confirm vendor support for the exact distribution and test non-root volume permissions.
- **Reference** — [Introduction](https://neo4j.com/docs/operations-manual/current/kubernetes/introduction/)

### Financial platforms and standards

#### T51 · QuantLib (Bridge)

- **Data and format** — CSV trade,curve,quote,valuationDate → NPV.
- **Implementation** — Load trade-to-curve and instrument-to-issuer links from valuation inputs. Return impacted trade IDs to QuantLib for repricing.
- **Value to test** — Reduce unnecessary recalculation.
- **Design question** — How many unaffected books rerun after one quote fix?
- **Acceptance check** — Revalue a full sample to detect missed dependencies.
- **Reference** — [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/)

#### T52 · Open Source Risk Engine / ORE (Bridge)

- **Data and format** — ORE XML portfolios plus exposure CSV nettingSet,EPE.
- **Implementation** — Link ORE exposure runs to netting sets, counterparties, scenario assumptions and collateral agreements.
- **Value to test** — Identify correlated collateral risk.
- **Design question** — Where is collateral issued by the borrower group?
- **Acceptance check** — Preserve legally reviewed netting boundaries and run IDs.
- **Reference** — [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/)

#### T53 · FINOS Legend (Bridge)

- **Data and format** — Model metadata JSON class,property,sourceColumn.
- **Implementation** — Extract approved model mappings and field dependencies from versioned project artifacts into a lineage graph.
- **Value to test** — Trace disputed figures to source.
- **Design question** — Can a risk owner trace semantic mappings across teams?
- **Acceptance check** — Mark manual and inferred transformations separately.
- **Reference** — [UBS](https://neo4j.com/customer-stories/ubs/?trk=public_post_comment-text)

#### T54 · FINOS Common Domain Model / CDM (Bridge)

- **Data and format** — Versioned CDM JSON event,priorState,parties.
- **Implementation** — Map normalized trade states, parties and lifecycle events to graph objects linked by predecessor IDs.
- **Value to test** — Reconstruct split or novated trades.
- **Design question** — Which lifecycle breaks survive ID matching?
- **Acceptance check** — Preserve original events. Test novations, allocations and cancellations.
- **Reference** — [Build applications with Neo4j and Java](https://neo4j.com/docs/java-manual/current/)

#### T55 · FINOS FDC3 (Bridge)

- **Data and format** — FDC3 instrument context JSON id.ISIN.
- **Implementation** — Receive instrument context in a desktop app and query a permissioned issuer and holdings API.
- **Value to test** — Surface issuer risk in a trader desktop.
- **Design question** — How many screens must traders consult?
- **Acceptance check** — Reauthorize per desktop action. A context message is not an entitlement.
- **Reference** — [Build applications with Neo4j and JavaScript](https://neo4j.com/docs/javascript-manual/current/)

#### T56 · QuickFIX (Bridge)

- **Data and format** — FIX tag-value 11,17,37,39,55,150.
- **Implementation** — Copy approved FIX drop-copy execution reports to Kafka and reconstruct order chains asynchronously.
- **Value to test** — Rebuild execution history across venues.
- **Design question** — What delays reconstruction after an exchange incident?
- **Acceptance check** — Keep the graph outside the matching path. Deduplicate replayed messages.
- **Reference** — [Neo4j Connector for Kafka](https://neo4j.com/docs/kafka/current/)

#### T57 · QuickFIX/J (Bridge)

- **Data and format** — FIX tags 11,41,17,32 → Java event DTO.
- **Implementation** — Translate execution reports in a Java adapter into linked order and fill events.
- **Value to test** — Resolve partial fills and amendments.
- **Design question** — How are replacement orders tied to original fills?
- **Acceptance check** — Scope IDs by session and date. Resolve cancel and replace chains.
- **Reference** — [Build applications with Neo4j and Java](https://neo4j.com/docs/java-manual/current/)

#### T58 · Aeron (Bridge)

- **Data and format** — Binary replay stream session,position,orderId.
- **Implementation** — Use an independent subscriber or archive replay to summarize venue and order links into Kafka.
- **Value to test** — Investigate ordering gaps without delaying execution.
- **Design question** — What is the capture latency budget?
- **Acceptance check** — Measure subscriber lag and sequence gaps without blocking publishers.
- **Reference** — [Neo4j Connector for Kafka](https://neo4j.com/docs/kafka/current/)

#### T59 · OpenGamma Strata (Bridge)

- **Data and format** — Java trade,curve,marketDataId → sensitivity CSV.
- **Implementation** — Capture calibration inputs and trade dependencies in Java, then request targeted sensitivity runs.
- **Value to test** — Prioritize affected valuation reruns.
- **Design question** — Which trades depend on a corrected fixing?
- **Acceptance check** — Version conventions and compare with complete recalculation.
- **Reference** — [Build applications with Neo4j and Java](https://neo4j.com/docs/java-manual/current/)

#### T60 · Eclipse Collections (Bridge)

- **Data and format** — Java multimap orderKey → fill records.
- **Implementation** — Group execution records by scoped order key in Java and submit bounded parameter batches.
- **Value to test** — Preserve partial-fill evidence at high volumes.
- **Design question** — Which aggregations discard execution detail?
- **Acceptance check** — Limit memory use and retain multiple partial fills.
- **Reference** — [Build applications with Neo4j and Java](https://neo4j.com/docs/java-manual/current/)

#### T61 · Deephaven Core (Bridge)

- **Data and format** — Tick table symbol,time,issuer → flagged row delta.
- **Implementation** — Export changed table rows at an interval through a Python adapter. Return issuer flags to live tables.
- **Value to test** — Spot real-time portfolio events.
- **Design question** — How soon do analysts see indirect exposures?
- **Acceptance check** — Handle removed rows, consistent snapshots and delayed updates.
- **Reference** — [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/)

#### T62 · Apache Fineract (Bridge)

- **Data and format** — REST JSON client,loan,guarantor,group.
- **Implementation** — Project authorized loan, client, guarantor and group data from API extracts into a related-borrower view.
- **Value to test** — Expose connected facilities.
- **Design question** — Are guarantors visible across branches?
- **Acceptance check** — Isolate tenants and avoid treating group membership as default evidence.
- **Reference** — [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/)

#### T63 · Mifos (Bridge)

- **Data and format** — Portal JSON clientId,verifiedHousehold,consent.
- **Implementation** — Display verified household obligations in a loan officer workflow via a backend service.
- **Value to test** — Prevent duplicate obligations and mistaken merges.
- **Design question** — How are shared family devices handled?
- **Acceptance check** — Require consent and a correction path for shared phones.
- **Reference** — [Build applications with Neo4j and JavaScript](https://neo4j.com/docs/javascript-manual/current/)

#### T64 · FINOS CALM (Bridge)

- **Data and format** — CALM JSON nodes,relationships,unique-id.
- **Implementation** — Parse architecture definitions into declared service dependencies and compare with observed traces.
- **Value to test** — Detect undocumented critical dependencies.
- **Design question** — Where does declared architecture differ from traffic?
- **Acceptance check** — Normalize service identities. Separate undocumented traffic from confirmed violations.
- **Reference** — [The #1 Platform for Connected Data](https://go.neo4j.com/rs/710-RRC-335/images/Neo4j-case-study-Vanguard-EN-A4.pdf#page=1)

#### T65 · FINOS Cloud Service Certification (Bridge)

- **Data and format** — Control CSV controlId,service,evidenceId,owner.
- **Implementation** — Map applicable control records to cloud services, evidence artifacts and owners using versioned imports.
- **Value to test** — Reduce repeated evidence collection.
- **Design question** — Which controls depend on expired evidence?
- **Acceptance check** — Require assessor sign-off. A linked document alone cannot demonstrate effectiveness.
- **Reference** — [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/)

### Runtime and graph capabilities

#### T66 · containerd (Ops)

- **Data and format** — Runtime JSON digest,pod,node,time.
- **Implementation** — Resolve runtime image digests to workloads and software bills of materials through an inventory collector.
- **Value to test** — Locate deployed vulnerable images.
- **Design question** — Which running workloads differ from deployment manifests?
- **Acceptance check** — Reconcile short-lived workloads and image aliases.
- **Reference** — [The #1 Platform for Connected Data](https://go.neo4j.com/rs/710-RRC-335/images/Neo4j-case-study-Vanguard-EN-A4.pdf#page=1)

#### T67 · KVM (Ops)

- **Data and format** — Inventory JSON vm,host,zone,observedAt.
- **Implementation** — Map virtual instances to physical hosts and failure domains from approved virtualization inventory.
- **Value to test** — Detect co-located recovery replicas.
- **Design question** — When was placement last verified?
- **Acceptance check** — Refresh after live migration and verify placement independently.
- **Reference** — [Introduction](https://neo4j.com/docs/operations-manual/current/kubernetes/introduction/)

#### T68 · GCC / LLVM (Bridge)

- **Data and format** — Compile commands JSON plus ELF library inventory.
- **Implementation** — Parse build metadata and linked libraries into dependencies for trading binaries.
- **Value to test** — Find vulnerable trading binaries.
- **Design question** — Which releases still embed an obsolete library?
- **Acceptance check** — Static linking and runtime loading require separate inventories.
- **Reference** — [The #1 Platform for Connected Data](https://go.neo4j.com/rs/710-RRC-335/images/Neo4j-case-study-Vanguard-EN-A4.pdf#page=1)

#### T69 · Neo4j GraphRAG for Python (Direct)

- **Data and format** — JSON question,chunkId,sourceSpan,pathIds.
- **Implementation** — Retrieve authorized passages plus dated issuer or instrument paths for a research assistant.
- **Value to test** — Ground issuer research in evidence.
- **Design question** — Which answers require joining filings to private holdings?
- **Acceptance check** — Demand source spans, abstention tests and document-level authorization.
- **Reference** — [GraphRAG for Python — neo4j-graphrag-python documentation](https://neo4j.com/docs/neo4j-graphrag-python/current/index.html)

#### T70 · Neo4j CDC (Direct)

- **Data and format** — Change stream cursor,operation,entityKey,version.
- **Implementation** — Stream selected committed graph changes to downstream consumers through the Kafka source connector.
- **Value to test** — Refresh case queues after a graph correction.
- **Design question** — What happens when a downstream consumer misses a delete?
- **Acceptance check** — Check edition and retention, checkpoint offsets and plan a full resync.
- **Reference** — [Introduction](https://neo4j.com/docs/cdc/current/) · [Neo4j Connector for Kafka](https://neo4j.com/docs/kafka/current/)

#### T71 · Neo4j Graph Data Science (Direct)

- **Data and format** — Projection node IDs and typed edge pairs → componentId.
- **Implementation** — Run weakly connected components on a filtered snapshot to propose investigation groups. Return component IDs to case tooling.
- **Value to test** — Group related alerts for review.
- **Design question** — How many separate alerts describe one network?
- **Acceptance check** — Exclude shared hubs and do not assume stable component IDs between runs.
- **Reference** — [Data science with Neo4j](https://neo4j.com/docs/getting-started/gds/) · [Introduction](https://neo4j.com/docs/graph-data-science-client/current/)

### Enterprise data systems

#### T72 · Oracle Database (Bridge)

- **Data and format** — Oracle NUMBER and VARCHAR2 facility rows → JDBC snapshot.
- **Implementation** — Extract a read-consistent loan snapshot via vendor JDBC into B. Map NUMBER scale explicitly.
- **Value to test** — Unify lending exposure across divisions.
- **Design question** — Which borrower groups span separate loan books?
- **Acceptance check** — Test equivalent totals across source SCNs.
- **Reference** — [Writing to Neo4j](https://neo4j.com/docs/spark/current/writing/)

#### T73 · IBM Db2 (Bridge)

- **Data and format** — Db2 DECIMAL balances and CHAR account IDs → JDBC extract.
- **Implementation** — Stage an approved account extract via IBM JDBC. Preserve original keys during normalization.
- **Value to test** — Include mainframe relationships in investigations.
- **Design question** — Are padded legacy keys causing missed joins?
- **Acceptance check** — Check code page and padding collisions before merging.
- **Reference** — [Writing to Neo4j](https://neo4j.com/docs/spark/current/writing/)

#### T74 · Databricks (Bridge)

- **Data and format** — Databricks Spark DataFrame runId,positionId,issuer.
- **Implementation** — Run C with a compatible Spark connector on a job cluster. Record governed table versions.
- **Value to test** — Reuse governed feature pipelines.
- **Design question** — Can model owners retrieve graph features in existing jobs?
- **Acceptance check** — Verify runtime compatibility and private connectivity.
- **Reference** — [Reading from Neo4j](https://neo4j.com/docs/spark/current/reading/) · [Writing to Neo4j](https://neo4j.com/docs/spark/current/writing/)

#### T75 · Snowflake (Bridge)

- **Data and format** — Snowflake view portfolio,issuer,weight → staged Parquet.
- **Implementation** — Unload a scoped holdings view into staged files for the C pipeline.
- **Value to test** — Expose hidden ownership concentration.
- **Design question** — Which hierarchy changes cause warehouse query rewrites?
- **Acceptance check** — Check masking and staged file expiry.
- **Reference** — [Writing to Neo4j](https://neo4j.com/docs/spark/current/writing/)

#### T76 · Elasticsearch (Bridge)

- **Data and format** — Elasticsearch JSON hits \_id,partyId,offset,acl.
- **Implementation** — Use a scoped search API in E. Resolve document hits to permitted assertions with the Python driver.
- **Value to test** — Find related cases across narrative records.
- **Design question** — Can reviewers move directly from a hit to its evidence?
- **Acceptance check** — Propagate ACL revisions and deleted document IDs.
- **Reference** — [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/) · [GraphRAG for Python — neo4j-graphrag-python documentation](https://neo4j.com/docs/neo4j-graphrag-python/current/index.html)

### Federation, metadata and authorization

#### T77 · Trino (Bridge)

- **Data and format** — Trino SQL result rows securityId,portfolioId,units,priceMinor,sourceCatalog → Bolt batch.
- **Implementation** — Federate PostgreSQL and Parquet holdings through Trino catalogs in F. Materialize only selected relationships in Neo4j with source catalog, source ID and effective dates.
- **Value to test** — Connect distributed holdings without copying every table.
- **Design question** — Which questions need a join across systems that no single warehouse holds?
- **Acceptance check** — Pin the query snapshot per catalog. Reconcile row counts and totals against each source.
- **Reference** — [Trino documentation](https://trino.io/docs/current/) · [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/)

#### T78 · Denodo (Bridge)

- **Data and format** — Denodo virtual view over JDBC, or Neo4j exposed to Denodo as a JDBC source.
- **Implementation** — Offer Denodo as the enterprise alternative to T77 with the same contract. Optionally expose graph results back to Denodo through the Neo4j JDBC driver.
- **Value to test** — Reuse an existing virtualization layer and its governance.
- **Design question** — Which views do business users already trust?
- **Acceptance check** — Requires a licensed Denodo instance. Without one, status stays _blocked_. Check that cached views are not stale.
- **Reference** — [Neo4j JDBC Driver](https://neo4j.com/docs/jdbc-manual/current/)

#### T79 · DataHub (Bridge)

- **Data and format** — DataHub GraphQL or metadata change events: dataset,field,dataJob,dashboard,owner,upstreams.
- **Implementation** — Import datasets, fields, pipelines, reports and ownership into Neo4j. Link them to portfolios, client accounts and investment decisions for F.
- **Value to test** — Find every report and owner downstream of a bad value.
- **Design question** — How complete is column-level lineage in the current catalog?
- **Acceptance check** — Handle soft-deleted entities and lineage edges that change between imports. Report coverage gaps instead of assuming completeness.
- **Reference** — [DataHub](https://github.com/datahub-project/datahub) · [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/)

#### T80 · OpenFGA (Bridge)

- **Data and format** — OpenFGA tuples user,relation,object plus authorization model ID → graph edges. Check request → allowed.
- **Implementation** — Read tuples and model versions through the OpenFGA API. Traverse candidate entitlement paths in Neo4j, then confirm each with a Check request.
- **Value to test** — Answer who could see an affected record, with an auditable reason.
- **Design question** — How long does an entitlement review for one incident take today?
- **Acceptance check** — Test delegated access, team membership and revocation. Any graph path that OpenFGA denies must not be shown as access.
- **Reference** — [OpenFGA documentation](https://openfga.dev/docs) · [Build applications with Neo4j and Python](https://neo4j.com/docs/python-manual/current/)

### Ontology and semantic interchange

#### T81 · Neo4j Ontology Graph Specification (Direct)

- **Data and format** — YAML or JSON model document with nodes, relationships, properties, constraints, data source mappings and tools.
- **Implementation** — Keep the graph model as one versioned document in contracts/. Generate constraints and import mappings from it. Serve its canonical read queries as the gateway's allowed queries.
- **Value to test** — Stop schema drift between ingestion, queries and AI tools.
- **Design question** — Where is the graph model written down today, and who approves changes?
- **Acceptance check** — Validate against the pinned JSON Schema and the format rules. Fail CI when a query uses a label or relationship type the document does not define.
- **Reference** — [Neo4j Ontology Graph Specification](https://neo4j.com/docs/ontology-graph-spec/)

#### T82 · Apache Ossie (Bridge)

- **Data and format** — Ossie ontology (concepts, relationships, requires, derived_by), mapping document and semantic model (datasets, fields, relationships, metrics) as YAML.
- **Implementation** — Convert Ossie concepts and mappings into the T81 document. Export metrics to a semantic layer through an Ossie converter. Keep both documents in step with a round-trip test.
- **Value to test** — Give BI, the graph and AI assistants one definition of each business metric.
- **Design question** — Which metric definitions disagree between BI tools today?
- **Acceptance check** — Pin the spec version, because it is incubating and may change. Report lossy conversions. The core relationship model has no many-to-many cardinality, so map those links explicitly.
- **Reference** — [Apache Ossie](https://ossie.apache.org/) · [Neo4j Ontology Graph Specification](https://neo4j.com/docs/ontology-graph-spec/)

#### T83 · FIBO (Bridge)

- **Data and format** — FIBO OWL modules → LinkML → Ossie concepts carrying FIBO IRIs.
- **Implementation** — Import only the Business Entities ownership and control concepts that B and G need. Record the FIBO IRI on each matching concept.
- **Value to test** — Reuse an industry vocabulary instead of inventing one.
- **Design question** — Which internal definitions differ from the industry standard, and why?
- **Acceptance check** — OWL conversion through LinkML can drop axioms. List what was dropped. Never treat a FIBO class match as a legal determination.
- **Reference** — [FIBO](https://spec.edmcouncil.org/fibo/)

## Scenario catalog

Each scenario applies the same contracts to another line of business and loads only its adapter set. Each adds domain fixtures beyond the tiny dataset unless the A–G walkthrough already supplies them. Treat IDs as candidate components. The scenario catalog (`contracts/scenarios.yaml`) distinguishes required adapters from optional comparisons.

Each scenario has a positive example, a near miss, an out-of-time example and a restricted example, with an answer key written before the query. Store money in minor units and include scope, source, observed time and effective time on every domain record.

| Fixture bundle              | Minimum additional data                                                          | Reference case                                                             |
| --------------------------- | -------------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| Lending and private credit  | CSV facility, borrower, guarantor, pledgedAsset, lienRank, amountMinor           | Two loans share one verified asset. A similar address is unrelated.        |
| Trading and exchanges       | FIX drop copy with session, trade date, order, replacement, fill and sequence    | Replay partial fills and a cancel. Only distinct executions count.         |
| Insurance                   | JSON claim, vehicle, repairer, payoutToken, site, policy plus treaty layer CSV   | Two suspicious combinations and one high-volume legitimate provider.       |
| Funds and ratings           | Parquet fund, underlying, weight, guarantee, tranche, pool, servicer             | Two paths reach one instrument. Preserve one economic position.            |
| Private equity and research | CSV deal, director, mandate, invoice, vendor, facility plus scoped PDFs          | Shared supplier under different names with a restricted counsel-only path. |
| Supervision                 | Versioned JSON filing, reporter, counterparty, predecessor, reportDate, revision | A corrected filing supersedes the old record without losing history.       |
| Operations and resilience   | OTLP spans, SBOM JSON, dependency YAML, roles CSV, release digests               | Primary and backup share a dependency that a zone-only inventory misses.   |

### S01 · Payments — Mule networks

**Head of fraud** — Which confirmed losses involved new accounts using infrastructure tied to earlier cases?

- **Data path** — Account → device → account → payee. Filter public devices, then rank two-hop links known before the transfer.
- **Approach** — Kafka feeds observations. Flink supplies velocity. Spring adds evidence to the existing alert queue in shadow mode.
- **Compare** — Current rules plus velocity vs same rules plus paths. Compare confirmed loss captured at equal alert volume and p99 latency.
- **Stack** — T05 Apache Kafka, T17 Apache Flink, T03 Spring Boot / Spring Framework, T19 Redis / Valkey, T26 Apache Avro, T35 XGBoost, T71 Neo4j Graph Data Science

### S02 · Banking — Beneficial ownership

**Head of financial crime** — How many reviews stall while analysts reconstruct indirect control?

- **Data path** — Company → shareholder → entity → person. Expand dated ownership paths, identify cycles and retain source documents.
- **Approach** — Project registry and KYC snapshots. Show path-level stakes and disputed identities for analyst review. Apply jurisdiction rules separately.
- **Compare** — Blind comparison with signed files. Track minutes per file and missed verified owners. Avoid double counting overlapping stakes.
- **Stack** — T07 PostgreSQL, T08 Apache Spark, T16 Apache Airflow, T39 React, T43 Keycloak, T44 Open Policy Agent, T83 FIBO

### S03 · Insurance — Organized claims fraud

**Special investigations director** — Do apparently independent claims share providers, payout accounts and vehicles?

- **Data path** — Claim → participant → repairer → other claim. Rank repeated combinations relative to local provider volume.
- **Approach** — Ingest claims in daily batches. Join document search results and graph evidence in the adjuster portal.
- **Compare** — Compare confirmed rings per 100 referrals and legitimate claims delayed against existing claim scores.
- **Stack** — T08 Apache Spark, T22 OpenSearch, T35 XGBoost, T40 Angular, T71 Neo4j Graph Data Science

### S04 · Enterprise — Risk report lineage

**Chief data officer** — If a field changes tonight, which submissions and signatories are affected?

- **Data path** — Column → transform → metric → report → owner. Traverse downstream across platforms and preserve code versions.
- **Approach** — Combine model mappings, workflow runs and repository changes. Generate an impact list before release.
- **Compare** — Replay known incidents against the catalog. Count missed reports and hours to signed impact assessment.
- **Stack** — T53 FINOS Legend, T16 Apache Airflow, T09 Git, T08 Apache Spark, T24 Apache Iceberg, T13 Jenkins, T79 DataHub, T82 Apache Ossie

### S05 · Asset management — Look-through concentration

**Portfolio risk head** — Which funds appear diversified until you expand ETFs, SPVs and issuer parents?

- **Data path** — Portfolio → fund → security → issuer → parent. Return weighted paths with as-of dates and explicit unknown coverage.
- **Approach** — Pin holdings in Iceberg. Expand component links in Neo4j. Aggregate validated weights in Spark by ultimate issuer.
- **Compare** — Compare hidden limit breaches and exposure reconciliation against the holdings engine. Exclude duplicated direct positions.
- **Stack** — T24 Apache Iceberg, T08 Apache Spark, T31 pandas, T55 FINOS FDC3, T61 Deephaven Core

### S06 · Private equity — Portfolio supplier overlap

**Operating partner** — Could one supplier interruption affect several portfolio companies under different vendor names?

- **Data path** — Portfolio company → supplier → ultimate parent → site. Resolve aliases and identify shared sites without sharing invoice details.
- **Approach** — Load approved procurement extracts into a restricted graph. Give deal teams masked overlap counts and owners for follow-up.
- **Compare** — Test on known outages. Measure spend newly attributed to common parents, validated precision and time to contact owners.
- **Stack** — T25 Apache Parquet, T06 Python / CPython, T44 Open Policy Agent, T39 React, T45 OpenSSH

### S07 · Ratings — Guarantee and support chains

**Head of credit research** — When a guarantor weakens, how quickly can you identify every potentially affected issue?

- **Data path** — Issue → guarantee → obligor → parent. Separate contractual support from inferred group relationships.
- **Approach** — Link instrument terms to cited filing passages. Route a dated review list to analysts upon a credit event.
- **Compare** — Replay downgrades against manual watchlists. Measure affected issue recall and irrelevant referrals. Keep rating decisions with committees.
- **Stack** — T22 OpenSearch, T69 Neo4j GraphRAG for Python, T06 Python / CPython, T42 TypeScript

### S08 · Regulation — Cross-firm exposure

**Supervisory analytics director** — How long does a team take to assemble a consistent picture of a stressed group across filings?

- **Data path** — Reporter → exposure → counterparty → legal group. Traverse common obligors and funding links by reporting vintage.
- **Approach** — Normalize identifiers and revisions, then export scoped networks for stress analysts. Suppress restricted counterparties.
- **Compare** — Compare group coverage, duplicate submissions and response hours with a known supervisory exercise. Simulations need independent validation.
- **Stack** — T54 FINOS Common Domain Model / CDM, T08 Apache Spark, T37 R, T44 Open Policy Agent, T24 Apache Iceberg, T83 FIBO

### S09 · Hedge funds — Event-driven research

**Head of research** — Which holdings depend on a company in the news through customers or suppliers?

- **Data path** — Holding → issuer → supplier → facility. Filter to links published before the event and surface cited evidence.
- **Approach** — Link licensed documents to entities. Deliver impacted securities to a notebook or live table for analyst review.
- **Compare** — Blind-rank historical events against ticker search. Measure relevant names in top 20 and lead time. Exclude hindsight data.
- **Stack** — T33 Jupyter, T31 pandas, T61 Deephaven Core, T69 Neo4j GraphRAG for Python, T22 OpenSearch

### S10 · Banking — AML investigation assembly

**AML operations lead** — How often do investigators reopen the same network in separate alerts?

- **Data path** — Alert → account → transfer → account → case. Group temporally feasible paths and prior reviewed links.
- **Approach** — Summarize historical payments by window. Expand to individual transactions only inside an authorized case.
- **Compare** — Compare minutes per resolved case, duplicate cases and missed links against current tooling. Association alone cannot establish wrongdoing.
- **Stack** — T23 Apache Hadoop, T18 Apache Cassandra, T05 Apache Kafka, T39 React, T44 Open Policy Agent, T71 Neo4j Graph Data Science

### S11 · Payments — Merchant collusion

**Acquiring risk director** — Which terminated merchants reappear with new storefronts and shared settlement details?

- **Data path** — Merchant → settlement token → merchant → beneficial owner. Require corroboration beyond shared processors.
- **Approach** — Feed merchant changes to a graph projection and post high-confidence candidates to onboarding review.
- **Compare** — Compare confirmed repeat entities per review and onboarding delays with exact merchant-ID matching.
- **Stack** — T28 RabbitMQ, T07 PostgreSQL, T03 Spring Boot / Spring Framework, T70 Neo4j CDC

### S12 · Banking — Scam proceeds tracing

**Payments recovery lead** — Can investigators find onward transfers while recall is still possible?

- **Data path** — Transfer → receiving account → later transfer. Enforce ascending timestamps, currency controls and hop limits.
- **Approach** — Stream settled events and corrections, then send candidate paths and receiving institutions to the recovery desk.
- **Compare** — Replay historical scams. Track time to first actionable lead and actual incremental recovery. Pooled funds limit attribution.
- **Stack** — T05 Apache Kafka, T27 Apache Camel, T17 Apache Flink, T02 OpenJDK, T12 NGINX

### S13 · Banking — Commercial credit groups

**Chief credit officer** — Where can borrowers accumulate separate limits despite common control or guarantees?

- **Data path** — Facility → borrower → controller or guarantor → borrower. Distinguish ownership, control and economic dependence.
- **Approach** — Link loan extracts to KYC entities and send proposed groups to credit officers for confirmation before aggregation.
- **Compare** — Compare verified exceptions found and analyst effort against the existing group hierarchy. Treat guarantees separately from drawn amounts.
- **Stack** — T07 PostgreSQL, T62 Apache Fineract, T63 Mifos, T31 pandas, T14 Apache Tomcat

### S14 · Banking — Mortgage misrepresentation

**Mortgage fraud head** — Do appraisers, brokers and buyers recur in unusual combinations across lenders or branches?

- **Data path** — Application → appraiser → property → buyer. Compare repeated patterns within local markets.
- **Approach** — Combine application IDs, property records and approved document attributes. Feed ranked clusters to quality control.
- **Compare** — Compare confirmed defects per sample at fixed review budget against file-level checks. Test regional bias.
- **Stack** — T08 Apache Spark, T34 scikit-learn, T22 OpenSearch, T40 Angular

### S15 · Wealth — Household service and referrals

**Advisor platform lead** — Where do separate client records cause duplicated outreach or missed service obligations?

- **Data path** — Person → authorized relationship → trust → account → advisor. Preserve purpose and expiry of each permission.
- **Approach** — Serve permitted household paths through the advisor desktop. Suggest coordinated reviews only for eligible clients.
- **Compare** — Compare duplicate contacts, completed reviews and opt-outs with CRM grouping. Never infer consent from an address.
- **Stack** — T55 FINOS FDC3, T41 Node.js, T43 Keycloak, T44 Open Policy Agent, T39 React

### S16 · Capital markets — Settlement failures

**Head of securities operations** — Which fails share a broken instruction, custodian or earlier allocation?

- **Data path** — Trade → allocation → instruction → custodian → fail. Group unresolved breaks by shared upstream dependency.
- **Approach** — Join order reports, post-trade messages and lifecycle changes. Route the common cause to one owner.
- **Compare** — Compare aged fails, resolution time and actual fees with ticket-by-ticket handling. Reconcile amended instructions.
- **Stack** — T54 FINOS Common Domain Model / CDM, T57 QuickFIX/J, T27 Apache Camel, T28 RabbitMQ, T60 Eclipse Collections

### S17 · Capital markets — Market abuse triage

**Surveillance director** — Which synchronized orders involve connected accounts across brokers or venues?

- **Data path** — Account → order → fill ← order ← account. Add independently verified control links and narrow time windows.
- **Approach** — Process drop copies asynchronously. Use venue and strategy context to prioritize existing alerts.
- **Compare** — Replay adjudicated cases against pairwise rules. Compare precision and case recall. Distinguish market making from collusion.
- **Stack** — T56 QuickFIX, T57 QuickFIX/J, T58 Aeron, T17 Apache Flink, T60 Eclipse Collections

### S18 · Exchanges — Market incident reconstruction

**Market operations head** — How long does it take to reconstruct an order through retries, venue hops and cancels?

- **Data path** — Session → order → replacement → execution. Retain sequence numbers and parent-child links.
- **Approach** — Consume an independent replay stream, reconcile gaps and return an ordered timeline to operations.
- **Compare** — Compare time to complete reconstruction and missing fills against log search. Require no measurable effect on matching latency.
- **Stack** — T58 Aeron, T56 QuickFIX, T22 OpenSearch, T02 OpenJDK

### S19 · Capital markets — Targeted repricing

**Head of valuation technology** — Which books must be rerun when a curve input is corrected?

- **Data path** — Quote → curve → model → trade → book. Follow dependency paths from changed quotes.
- **Approach** — Derive a candidate trade list, call the existing pricing library, then compare results with a full run.
- **Compare** — Track compute hours and missed changed valuations against full repricing. Fall back when dependency coverage is incomplete.
- **Stack** — T51 QuantLib, T59 OpenGamma Strata, T16 Apache Airflow, T32 NumPy, T09 Git, T79 DataHub

### S20 · Capital markets — Counterparty wrong-way risk

**Counterparty risk director** — Which collateral weakens alongside the counterparty it protects against?

- **Data path** — Trade → netting set → collateral → issuer → counterparty group. Flag common control and correlated sectors separately.
- **Approach** — Connect ORE results to issuer hierarchies and agreements. Send flagged scenarios back for exposure calculation.
- **Compare** — Measure verified concentrations, scenario turnaround and reconciliation to approved exposure totals. Never infer legal netting.
- **Stack** — T52 Open Source Risk Engine / ORE, T54 FINOS Common Domain Model / CDM, T38 SciPy, T31 pandas

### S21 · Private equity — Deal conflict checks

**General counsel** — Which co-investors, advisers or directors overlap with restricted mandates?

- **Data path** — Deal → director → company → mandate. Search verified identities across deal rooms under information barriers.
- **Approach** — Run a segregated conflicts service returning a review token to deal teams and evidence only to counsel.
- **Compare** — Compare missed known conflicts and clearance hours with list screening. Negative-test disclosure to unauthorized teams.
- **Stack** — T07 PostgreSQL, T43 Keycloak, T44 Open Policy Agent, T12 NGINX

### S22 · Private credit — Covenant and collateral overlap

**Portfolio monitoring lead** — Are multiple borrowers pledging related assets or relying on the same sponsor support?

- **Data path** — Loan → pledge → asset ← pledge ← loan. Preserve lien priority, effective dates and documentation.
- **Approach** — Match asset identifiers across servicing extracts. Route uncertain matches and source clauses to counsel.
- **Compare** — Measure verified duplicate pledges, false matches and review time versus spreadsheet reconciliation. Confirm enforceability independently.
- **Stack** — T45 OpenSSH, T22 OpenSearch, T06 Python / CPython, T69 Neo4j GraphRAG for Python

### S23 · Insurance — Catastrophe accumulation

**Chief underwriting officer** — How many insured sites depend on a single port or infrastructure provider?

- **Data path** — Policy → site → utility or port → region. Include contingent interruption dependencies with evidence grades.
- **Approach** — Join geospatial hazard outputs to insured networks. Feed matched policies into the existing catastrophe model.
- **Compare** — Compare validated affected sites and rerun time with geographic aggregation. Do not sum overlapping policy limits.
- **Stack** — T08 Apache Spark, T25 Apache Parquet, T37 R, T31 pandas

### S24 · Reinsurance — Treaty overlap

**Head of ceded risk** — Where do treaty chains return exposure to the same group or leave gaps?

- **Data path** — Policy → layer → treaty → reinsurer → parent. Preserve attachment points and expiry.
- **Approach** — Trace common reinsurers and hand layer paths to the treaty engine for scenario-specific calculations.
- **Compare** — Compare verified gaps and time to reconcile net exposure with treaty spreadsheets. Respect waterfall order.
- **Stack** — T07 PostgreSQL, T38 SciPy, T37 R, T16 Apache Airflow

### S25 · Asset management — Distribution intelligence

**Head of intermediary sales** — Which eligible advisers use related strategies elsewhere on an approved platform?

- **Data path** — Advisor → firm → platform → approved product. Traverse gaps only within mandate and distribution permissions.
- **Approach** — Join CRM activity to approved lists. Offer relationship managers an explanation for each proposed contact.
- **Compare** — Randomize eligible teams against CRM targeting. Track qualified meetings and incremental net flows after fees and cannibalization.
- **Stack** — T07 PostgreSQL, T31 pandas, T41 Node.js, T44 Open Policy Agent

### S26 · Ratings — Structured finance surveillance

**Structured credit lead** — Which securitizations share servicers or underlying collateral after a disruption?

- **Data path** — Tranche → pool → asset → servicer. Follow cross-deal asset IDs and reporting dates.
- **Approach** — Load trustee snapshots, resolve servicer aliases and send affected pools to existing cash-flow models.
- **Compare** — Compare missed deals and analyst time with deal-by-deal search. Evaluate vintage gaps separately.
- **Stack** — T24 Apache Iceberg, T25 Apache Parquet, T08 Apache Spark, T33 Jupyter

### S27 · Regulation — Trade reporting quality

**Market oversight lead** — Which unmatched trade reports are explained by novations or inconsistent identifiers?

- **Data path** — Submission → transaction → predecessor → party. Pair counterparties and flag impossible state transitions.
- **Approach** — Map lifecycle events into canonical records and queue unresolved chains with source evidence.
- **Compare** — Compare unexplained breaks per million reports and time to correction with exact transaction-ID pairing.
- **Stack** — T54 FINOS Common Domain Model / CDM, T26 Apache Avro, T05 Apache Kafka, T16 Apache Airflow

### S28 · Enterprise — Operational resilience

**Head of technology risk** — If a provider region fails, which critical services lose both primary and backup paths?

- **Data path** — Business service → application → host → zone → vendor. Compare primary and recovery dependencies.
- **Approach** — Combine declared architecture, trace aggregates, runtime inventory and cloud evidence. Test common dependencies in an exercise.
- **Compare** — Compare missed impacted services and time to notify owners with the CMDB. Validate inferred links in a drill.
- **Stack** — T64 FINOS CALM, T65 FINOS Cloud Service Certification, T30 OpenTelemetry, T66 containerd, T67 KVM, T01 Linux, T04 Kubernetes, T50 OKD / OpenShift

### S29 · Enterprise — Software supply chain

**Application security lead** — Which vulnerable library versions actually reach critical deployed trading services?

- **Data path** — Library → build → image → workload → service. Trace deployed versions and assign remediation owners.
- **Approach** — Link build records and runtime digests. Open scoped work items with evidence for the responsible teams.
- **Compare** — Compare time to identify owners and verified affected deployments against repository search. Presence alone cannot establish exploitability.
- **Stack** — T09 Git, T49 Apache Maven, T68 GCC / LLVM, T13 Jenkins, T11 Docker Engine / Moby, T66 containerd, T46 Argo CD

### S30 · Enterprise — Entitlement review

**Identity governance lead** — Can a user reach a sensitive dataset through several nested groups or inherited roles?

- **Data path** — User → group → role → resource → dataset. Attach grant source and effective dates.
- **Approach** — Import grants into a separate analytical graph. Ask the policy engine to validate candidate access paths.
- **Compare** — Compare verified excess grants and review time with flat access exports. Include deny rules and temporary exceptions.
- **Stack** — T43 Keycloak, T44 Open Policy Agent, T06 Python / CPython, T10 OpenSSL, T47 Istio, T80 OpenFGA

### S31 · Enterprise — Legacy modernization

**Application portfolio head** — What breaks when a team extracts a service from a shared application?

- **Data path** — Module → procedure → table ← other module. Identify cycles and consumers across release boundaries.
- **Approach** — Combine static dependencies with runtime traces. Create migration groups and regression scopes before cutover.
- **Compare** — Compare missed consumers and post-release defects with existing dependency maps. Exercise rare month-end flows.
- **Stack** — T09 Git, T14 Apache Tomcat, T30 OpenTelemetry, T49 Apache Maven, T13 Jenkins, T02 OpenJDK

### S32 · Enterprise — Graph service reliability

**Platform engineering head** — How will investigators know if the network view is healthy but yesterday’s data is showing?

- **Data path** — Source → batch → graph snapshot → API → queue. Track the last reconciled source watermark for each workflow.
- **Approach** — Publish lag beside query metrics. Test restore, stale-data banners and traffic failover with approved infrastructure tools.
- **Compare** — Compare simulated incident detection and recovery with host-only monitoring. Count decisions made on stale data.
- **Stack** — T20 Prometheus, T21 Grafana, T29 HAProxy, T15 Ansible, T48 OpenTofu, T10 OpenSSL, T46 Argo CD, T04 Kubernetes, T50 OKD / OpenShift, T47 Istio

### S33 · Payments — Synthetic identity detection

**Head of credit fraud** — Which thin-file applicants reuse identity fragments associated with earlier bust-outs?

- **Data path** — Applicant → phone token → prior applicant → default event. Exclude known recycling windows and shared business contacts.
- **Approach** — Compare simple graph counts, boosted trees and an external neural model on the same dated network extracts.
- **Compare** — Measure attributable fraud loss per booked cohort at equal approvals. Test for leakage and disparate errors before any decision use.
- **Stack** — T36 PyTorch, T35 XGBoost, T07 PostgreSQL, T71 Neo4j Graph Data Science

### S34 · Hedge funds — Prime broker concentration

**Fund treasurer** — Do different financing arrangements depend on a single clearing group?

- **Data path** — Position → financing agreement → broker → clearing member → parent. Identify shared dependencies across funds.
- **Approach** — Join daily financing files and collateral obligations to the legal entity hierarchy and send scenarios to treasury.
- **Compare** — Compare time to estimate replacement funding and uncovered dependencies against broker totals. Validate segregation terms.
- **Stack** — T45 OpenSSH, T31 pandas, T38 SciPy, T33 Jupyter

### S35 · Private equity — Deal sourcing

**Origination partner** — Which target executives have a credible introduction through prior portfolio relationships?

- **Data path** — Partner → prior board → director → target. Restrict paths to verified overlaps in time and authorized contacts.
- **Approach** — Add consented relationship paths to CRM opportunities and ask the relationship owner to confirm introductions.
- **Compare** — Compare meetings per eligible target with cold outreach using matched cohorts. Track stale links and declines.
- **Stack** — T07 PostgreSQL, T41 Node.js, T42 TypeScript, T44 Open Policy Agent

### S36 · Insurance — Subrogation recovery

**Claims recovery lead** — Which paid claims share a potentially liable contractor or defective part?

- **Data path** — Claim → incident → installed part → contractor. Identify repeated combinations supported by invoices.
- **Approach** — Extract proposed links from adjuster notes, verify them against documents and send grouped leads to recovery counsel.
- **Compare** — Compare net recoveries after legal expense and referral precision with manual sampling. Confirm liability independently.
- **Stack** — T22 OpenSearch, T69 Neo4j GraphRAG for Python, T40 Angular, T06 Python / CPython

### S37 · Banking — Sanctions change impact

**Sanctions operations lead** — After a list update, which customers need a fresh review because a controlling owner changed?

- **Data path** — Listed entity → intermediate owner → customer → pending case. Preserve match confidence and dated control evidence.
- **Approach** — Use a verified screening feed to seed bounded expansion, then send cases to the existing policy and review system.
- **Compare** — Replay list changes. Compare time to identify confirmed impacted parties and reviewer burden versus full rescreening. Keep required checks active.
- **Stack** — T05 Apache Kafka, T07 PostgreSQL, T03 Spring Boot / Spring Framework, T44 Open Policy Agent

### S38 · Asset management — Mandate compliance

**Investment compliance officer** — Which indirect holdings require a review when an exclusion list changes?

- **Data path** — Mandate → portfolio → pooled vehicle → issuer → restricted activity. Attach rule versions and exceptions.
- **Approach** — Send paths and weights to the existing mandate engine. Flag stale fund disclosures for follow-up.
- **Compare** — Compare confirmed exceptions and unexplained alerts with direct holdings screening. Validate thresholds by mandate.
- **Stack** — T24 Apache Iceberg, T31 pandas, T55 FINOS FDC3, T16 Apache Airflow

### S39 · Regulation — Complaint clusters

**Consumer protection director** — Which complaints concern the same operator using different brands and intermediaries?

- **Data path** — Complaint → brand → broker → licensee. Resolve dated aliases and expose only redacted evidence.
- **Approach** — Combine licensed firm registers and complaint search with graph clusters for triage by supervisors.
- **Compare** — Compare validated recurring operators and time to escalation with keyword search. Normalize for firm size and reporting bias.
- **Stack** — T22 OpenSearch, T71 Neo4j Graph Data Science, T44 Open Policy Agent, T06 Python / CPython

### S40 · Enterprise — Model risk governance

**Head of model validation** — Which decisions need reassessment after a training dataset or feature is corrected?

- **Data path** — Field → feature → model version → endpoint → decision process. Track deployed versions and validation status.
- **Approach** — Join workflow metadata, registry exports and release records. Notify validators of affected production models.
- **Compare** — Replay corrected feeds and compare missed dependencies and inventory hours with model register lookups. Verify manual overrides.
- **Stack** — T16 Apache Airflow, T09 Git, T34 scikit-learn, T36 PyTorch, T53 FINOS Legend, T46 Argo CD, T79 DataHub

## Release gates and handoff

| Milestone                 | Required evidence before advancing                                                                                                                           |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| M0 · Contracts            | Validated graph ontology document, seed checksum, schema validation, exact golden answers, access matrix, isolated reset and documented source mappings      |
| M1 · B and A              | Working graph and SQL baseline, real Kafka sink, replay and reversal tests, correction history, tenant isolation                                             |
| M2 · C                    | Round-trip Spark test with Iceberg snapshot, group reconciliation, duplicate path and stale snapshot tests                                                   |
| M3 · D                    | Reproducible feature and model runs, point-in-time tests, comparable baselines and exported results                                                          |
| M4 · E                    | Two retrieval modes, citations, redaction tests, negative answers and prompt-injection fixtures                                                              |
| M5 · F                    | Federated holdings reconciled to sources, imported lineage with coverage gaps reported, OpenFGA checks for delegation and revocation, exact incident totals  |
| M6 · G                    | Valid Ossie and Neo4j ontology documents in step, version diff moves only B, C and E, external metric matches the graph, assistant names its version         |
| M7 · Analyst console and operations | One-command end-to-end verification, visible freshness and backend modes, failure injection, repeatable reset, recorded runs                       |
| M8 · Extension matrix     | Every ID has a testable adapter or a clearly stated dependency blocker. Every scenario has a fixture, comparator and owner. Report live coverage separately. |

### Measuring value

Run equal inputs, equal observation windows and equivalent compute budgets. Include the institution's best existing implementation wherever possible. Measure cold and warm runs separately. Log versions, concurrency, dataset size, p50/p95/p99, peak memory, throughput, freshness, error rates and fully loaded cost. Include time to build and maintain projections. Report unresolved entities and permissions-related exclusions.

- **Capacity value** = annual eligible cases × minutes saved ÷ 60 × loaded hourly rate × realizable fraction. Distinguish time released from cash saved.
- **Loss reduction** = incremental confirmed prevented loss less intervention expense, customer friction and any foregone recoveries. Validate with controlled interventions.
- **Revenue** = incremental qualified opportunities × observed conversion rate × contribution per conversion, adjusted for displacement.
- **Net benefit** = nonoverlapping realized benefits less licenses, infrastructure, engineering and operating costs. Record uncertainty and stop when a simpler baseline meets the goal at lower cost.

### Extending the reference

This file is the implementation contract. New work follows the order the reference was built in: the contracts and the graph ontology document first, then a seeded vertical slice tested against a real local Neo4j instance, then the specialized profiles. Keep a runnable default after each increment. Report commands executed, failed assertions, missing credentials and measured results. Never mark a fixture exchange as a verified vendor integration.

### Published examples

These vendor-published examples motivate the scenarios. They do not establish the results of this reference implementation or the exact adapter combinations.

- [UBS — risk data lineage](https://neo4j.com/customer-stories/ubs/?trk=public_post_comment-text)
- [Allianz Benelux — customer profiles and fraud](https://neo4j.com/blog/fraud-detection/graph-for-customer-golden-profile-fraud-detection-5-minute-interview-allianz-benelux/)
- [Vanguard — application dependencies](https://go.neo4j.com/rs/710-RRC-335/images/Neo4j-case-study-Vanguard-EN-A4.pdf#page=1)
- [Payments provider — fraud investigation](https://neo4j.com/customer-stories/fortune-500-financial-services-company/)
