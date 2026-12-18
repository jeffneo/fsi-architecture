# ADR-006 · Extension matrix: adapter contracts, ontology bundles and scenario comparators

Status: accepted · 2026-12-18

## Context
Phase 8 (M8) covers the rest of the catalogue (T01–T83) and the 40 scenarios. The README gate says three things:
- Every ID has a testable adapter or a clearly stated dependency blocker.
- Every scenario has a fixture, a comparator and an owner.
- Live coverage is reported separately from fixture coverage.

Most of the products in the catalogue are not part of the reference stack. Several cannot run on a laptop, or need a paid account. Without one rule for every ID, the status labels would mean different things for different entries.

## Decision
- **One adapter shape.** Each new adapter is `adapters/Txx_<slug>/contract.py`, with fixtures in the product's real format and `expected/` answers written and reviewed before the code that has to match them.
  - Each adapter has at least two cases: the happy path and the edge case from the README's acceptance check.
  - `exchange()` is pure and deterministic. Its result has three parts:
    - normalized records, checked against a JSON Schema;
    - a graph effect, checked against the core or a bundle ontology and applied twice under a synthetic run `x-<id>`;
    - an operational outcome, for facts the graph does not hold.
  - `--apply` runs under a scratch tenant per real tenant (`N@x-t30`). Scenario bundles load the same source systems through the same adapters, so their keys are the adapter's keys, and every run shares tenant N. The apply also refuses any key another run owns, as bundle loads do.
  - The evidence records the source digest, normalized result, expected effect, actual outcome, build commit and whether the tree was dirty. It goes in `evidence/adapters/<id>/`, which is not committed.
- **Status is derived, never typed.** `python -m adapters.tools.manifest contracts` sets the manifest status from the evidence:
  - A failing contract is `failed`.
  - A passing contract is `fixture only`.
  - `live verified` needs a passing live check that reports the exact version the contract pins.
  - Adapters built in architectures A–G keep their own tests (their `testCommand`) and the statuses recorded in their phases.
- **One live rule, three kinds.** The live check sends the happy fixture through the real product, reads back what the product returns, and runs the adapter on that. The result must equal `expected/happy.json`.
  - `service`: containers from the adapter's `live/compose.yml`, with ports on loopback only, generated credentials and memory limits.
  - `library`: the pinned package runs in process. Java libraries run in a small Maven project under `live/`.
  - `tool`: a local CLI such as git, openssl or clang. The version pinned is the one this laptop reports.
  - A product that cannot run here (no cloud account, no KVM on Apple silicon, amd64-only images, a cluster needed) gets a `live_blocker` saying exactly what is missing and what was tried. It stays `fixture only`.
  - Live checks do not run in CI. CI runs every contract with the `extensions` extra, and the bundle and scenario checks.
- **A dirty tree is recorded, not hidden.** A live check run before a commit stores the parent commit and `dirtyTree: true`. Run `make verify-live` again on a clean tree to get a reproducible `lastVerifiedCommit`.
- **Domain data goes in ontology bundles, not the core.** `contracts/ontology/bundles/<name>.yaml` adds domain labels to the core contract (v0.8.0) for a domain's scenarios. Rules:
  - A bundle only adds. It never redefines a core label or id.
  - Every node carries the envelope and one KEY `[tenant, id]`. Every relationship carries the envelope and a KEY `[tenant, source, sourceId, version]`.
  - Names are global across bundles. A relationship type may be reused only with identical properties, because constraints apply per type.
  - Core labels (Party, Account, Security, Portfolio, Document, Dataset, …) are reused as endpoints.
  - `graph.bundles --check` enforces these rules and looks for collisions between bundles.
  - Each bundle loads into its own run `s-<bundle>` in a separate local database, `scenarios` (`NEO4J_SCENARIO_DATABASE`). Adapter applies go there too.
    - Every run shares tenant N, and the core tools filter by tenant, not run. Bundle data in the main database (`neo4j`) therefore changed architecture E's answers: a funds bundle portfolio showed up in the concentration question.
    - The main database holds only the architectures' runs. The core scenarios read the reference run (`demo42`) there, read-only.
- **Bundles beyond the README table.** The README's bundle table has no payments bundle and no core bundle.
  - Payment scenarios (S10, S11, S12, S15, S33) get a `payments` bundle.
  - S01, S02, S04 and S05 run read-only on `demo42` with the core's canonical tools, as bundle `core`.
- **Comparators are graph vs incumbent, against answer keys.** Each scenario's answer key is written before its query.
  - The key is `seed/answers/scenarios/<S>.json`, with four cases: positive, near miss, out of time and restricted.
  - The graph side may call only canonical tools (`ctx.tool`).
  - The baseline is the README's "Compare" incumbent, written in Python over the same source tables.
  - Both sides are scored on the same metric.
  - `catalog built` marks a scenario `fixture only` and records which adapters its comparator needs.
- **Owners are stakeholder roles.** A scenario's `owner` is the README's stakeholder role for its group. Its assigned owner (`fieldOwner`) is null until a named person takes it. Coverage reports how many are assigned.

## Consequences
- `make report` writes `evidence/coverage.json`. It lists fixture coverage, then live coverage (by kind and version) separately, with each live blocker beside its ID.
- A new adapter or scenario follows `docs/extension-matrix.md`. Nothing else has to change: the harness, manifest sync and tests find it by path.
- A `live verified` label is only as fresh as its evidence. Upgrading the product means changing the pin and running the check again. A mismatch fails, and the status drops back to `fixture only`.
- Bundles keep domain models out of the core contract, so architectures A–G and their golden tests are unaffected by Phase 8.
