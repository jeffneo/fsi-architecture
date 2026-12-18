# ADR-002 · Temporal identity and versioning

Status: accepted · 2026-12-17

## Decision
- Every node and relationship carries the envelope: `tenant, source, sourceId, version, observedAt, effectiveFrom`, optional `effectiveTo`, and `run`.
- Times are UTC `ZONED DATETIME`. Intervals are `[effectiveFrom, effectiveTo)`; a missing `effectiveTo` is open-ended.
- Entity nodes (Party, Account, Device, Case, Security, Portfolio, …) are keyed by `(tenant, id)`.
- Versioned facts (Payment, OwnershipAssertion, Price) are separate nodes keyed by `(tenant, source, sourceId, version)`. Corrections append a version and link it with `SUPERSEDES`. Nothing is updated in place.
- An as-of query keeps records with `observedAt <= cutoff`, picks the latest version per `(tenant, source, sourceId)`, and respects retractions. Query-facing projections (`OWNS`, …) are derived per snapshot from the raw layer and record the cutoff and ontology version used.
- Money is integer minor units with an ISO currency. Prices are integers with an explicit `priceScale`. Shares are integer basis points.
- All fixtures can coexist in one database because visibility is decided by `observedAt`, not by loading order. The B correction is still loaded separately so the switch from the original to the corrected answer can be shown as its own step.
- `run` marks a synthetic namespace. Reset deletes exactly one run and refuses anything else.

## Consequence
Uniqueness follows the README: `(tenant, id)` per entity label. Two runs of the same fixture therefore cannot share a database; the loader refuses to merge into nodes owned by another run.
