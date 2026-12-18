# ADR-000 · Ontology-first graph model

Status: accepted · 2026-12-17

## Context
The README requires one contract for the graph model that drives constraints, imports and the queries the gateway and the E assistant may run (T81). Reference architecture G also needs business definitions that travel to semantic layers and BI tools (T82 Apache Ossie).

## Decision
- `contracts/ontology/connected-finance.yaml` is the graph model, written in the Neo4j Ontology Graph Specification format, pinned to schema 3.0.0 (`contracts/ontology/schema/ogs-3.0.0.schema.json`, a vendored copy).
- Constraints and indexes are generated from it (`graph/migrate.py`). Nothing else creates schema.
- Seed and fixture imports are declared as its `data_source_tables` and `data_source_mappings` and executed by a generic loader (`graph/load.py`). There is no hand-written import Cypher.
- Canonical read queries live in `extensions.tools`. The gateway and retrieval service may call only those. CI fails when a tool uses a label or relationship type the document does not define.
- Apache Ossie is the exchange format at the edges (G). Ossie documents are converted into this document, never the other way round as a source of truth. Ossie is incubating, so its version is pinned when G starts.

## Consequences
- Validation has two layers: the JSON Schema, and our reference-rule check (`graph/ontology.py`), because the schema cannot check references inside a document.
- The spec's own libraries (JVM, JS/TS, Go, Rust) are not used yet. Python reads the YAML directly. Revisit if we need the spec's own rule validators.
- The document grows phase by phase. Projection relationships for later architectures are declared now so queries can be checked against them.

## Note · Phase 6 (architecture G), 2026-12-18
- Ossie was pinned when G started: spec 0.3.0.dev0 at `apache/ossie@42f87ad`, converters at `apache/ossie-converters@a94596d` (`contracts/ossie/README.md`).
- The direction held. The Ossie documents for each business definition generate a graph document per version (`graph/generated/ontology/`) that is held in step with this contract by test, never merged into it automatically.
- A business definition is data, not schema. The definitions are loaded as `OntologyVersion` nodes, and the canonical tools that depend on one take a `definitionId` and dispatch on its rule. Choosing or comparing definitions is a parameter, not a contract change, and this contract's version (0.8.0 since Phase 7) stays distinct from the business definition's version (`cf-control@1`, `@2`).
- Only two rule forms are supported (verified control on every hop, stake above a threshold on every hop). Any other is refused by the bridge rather than translated approximately.
