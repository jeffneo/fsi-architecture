# ADR-000 · Ontology-first graph model

Status: accepted · 2026-12-17

## Context
The README requires one contract for the graph model that drives constraints, imports and the queries the gateway and the E assistant may run (T81). Scene G also needs business definitions that travel to semantic layers and BI tools (T82 Apache Ossie).

## Decision
- `contracts/ontology/connected-finance.yaml` is the graph model, written in the Neo4j Ontology Graph Specification format, pinned to schema 3.0.0 (`contracts/ontology/schema/ogs-3.0.0.schema.json`, a vendored copy).
- Constraints and indexes are generated from it (`graph/migrate.py`). Nothing else creates schema.
- Seed and fixture imports are declared as its `data_source_tables` and `data_source_mappings` and executed by a generic loader (`graph/load.py`). There is no hand-written import Cypher.
- Canonical read queries live in `extensions.tools`. The gateway and retrieval service may call only those. CI fails when a tool uses a label or relationship type the document does not define.
- Apache Ossie is the exchange format at the edges (G). Ossie documents are converted into this document, never the other way round as a source of truth. Ossie is incubating, so its version is pinned when G starts.

## Consequences
- Validation has two layers: the JSON Schema, and our reference-rule check (`graph/ontology.py`), because the schema cannot check references inside a document.
- The spec's own libraries (JVM, JS/TS, Go, Rust) are not used yet. Python reads the YAML directly. Revisit if we need the spec's own rule validators.
- The document grows phase by phase. Projection relationships for later scenes are declared now so queries can be checked against them.
