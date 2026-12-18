# ADR-004 · Authorization

Status: accepted · 2026-12-17

## Decision
- The gateway derives tenant, persona and purpose from authenticated context. Clients never send tenant.
- Until Keycloak lands, a signed development token stub is used and every response labels it as such.
- Permissions apply to every node, edge, citation, count and export (`contracts/access/matrix.yaml`).
- For reference architecture F, OpenFGA is the decision point. Tuples copied into Neo4j propose candidate paths; an OpenFGA Check confirms each one, and both are recorded.
