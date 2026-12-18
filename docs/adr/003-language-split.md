# ADR-003 · Language split

Status: accepted · 2026-12-17

## Decision
- Python (managed with uv) for the seed generator, loader, migrations, jobs, models, retrieval and tests.
- Java 21 with Spring Boot for the case gateway (Phase 1), using the Java driver and only canonical queries from the ontology document.
- React and TypeScript for the console, with the Neo4j Visualization Library for paths (Phase 7).

## Consequence
Two runtimes to pin. The gateway reads tool queries from the ontology document at startup so Python and Java cannot drift.
