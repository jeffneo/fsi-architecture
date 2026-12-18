# Extension matrix: adapters, bundles and scenarios (Phase 8, M8)

README M8: "Every ID has a testable adapter or a clearly stated dependency blocker. Every scenario has a fixture,
comparator and owner. Report live coverage separately." Decisions are recorded in docs/adr/006. This page is the
how-to.

## Status rules

| Status | Meaning |
| --- | --- |
| fixture only | The adapter's contract passes on its own fixtures: source records in the vendor's format, normalized records valid against the adapter's schema, a graph effect valid in its ontology, all equal to a hand-checked answer key. |
| live verified | Also: the live check passed against the real product at the pinned version, here. For a service, a container from the adapter's `live/compose.yml`. For a library, the pinned package in-process. For a tool, a local CLI. The live check sends the happy fixture through the product, reads back what the product returns and runs the adapter on that; the result must equal `expected/happy.json`. |
| blocked | No contract could be built: the stated dependency is missing. Rare: almost every format can have a fixture contract. A missing product only blocks **live** verification; that is stated as `live_blocker`. |

Live coverage is reported separately from fixture coverage (`make report`). Never describe a fixture exchange as a
verified vendor integration.

## An adapter

```
adapters/T19_valkey/
  __init__.py
  contract.py                    CONTRACT = Contract(...) and the pure exchange() function
  fixtures/happy.<ext>           source records in the vendor's own format
  fixtures/edge.<ext>            the README acceptance check's edge case
  expected/happy.json            the answer key: {"normalized": [...], "effect": {...} | null, "outcome": {...}}
  expected/edge.json
  schema/normalized.schema.json  JSON Schema of one normalized record (additionalProperties: false)
  live/compose.yml               services only: the pinned product, loopback ports, memory cap
  live/...                       config the live check mounts; live/out/ is git-ignored scratch
```

`adapters/T30_opentelemetry` is the reference.

- **exchange(raw, case) -> Exchange** is pure and deterministic: no network, no clock, no randomness, no environment.
  - It parses the vendor format with the pinned library or the standard library and returns three things:
    - **normalized**: the README "Data and format" projection, one record per source record.
    - **effect**: graph upserts built with `node()`/`rel()`, or None if the effect is operational only.
    - **outcome**: what an operator would see, such as accepted and rejected counts with reasons, alerts or metrics.
  - Sort every list.
- **Graph effects** are written in the terms of an ontology. Use `ontology="core"` for the core contract, a bundle name such as `"operations"`, or None.
  - Every node and relationship carries the envelope: tenant, source, sourceId, version, observedAt, effectiveFrom, and run (the adapter's `x-<id>`, e.g. `x-t19`).
  - Nodes merge on (tenant, id). Relationships merge on (tenant, source, sourceId, version).
  - Fixture ids start with the adapter id (`T19-A1`) so they never collide with another run's keys.
  - The harness checks labels, keys, property names and types, and required properties against the ontology. `make verify-adapter ID=T19 APPLY=1` also merges the effect into Neo4j twice and counts.
- **The edge case** is the README acceptance check, made concrete. Some acceptance checks need production (for example "test restore time on the real storage class"). For those, test the part a fixture can show and say in the case note what remains.
- **Answer keys** are written from the fixture's design and checked by hand: counts, sums, which records are rejected and why.
  - `--write-expected` may produce a first draft. Read every value against the fixture before keeping it; a key that just copies the code's output proves nothing.
- **Live checks.**
  - Compose files pin an exact image tag. Bind ports as `"127.0.0.1::<port>"` (an ephemeral loopback port; read it with `env.port()`) and set `mem_limit`.
  - Use only generated, synthetic, loopback-only credentials written in the compose file. Never mount secrets.
  - The harness starts the project `cf-live-<id>` with `--wait` and always runs `down -v` afterwards.
  - Read the version from the product itself: an API, `--version` or a metrics label.
  - If the image does not run on this machine (for example amd64-only and unusably slow), or the product needs a licence, an account or hardware we don't have, set `live=None` and give a precise `live_blocker`. Record what was tried.

Commands:
```
make verify-adapter ID=T19            # contract
make verify-adapter ID=T19 LIVE=1     # + live check
make verify-adapter ID=T19 APPLY=1    # + graph effect into Neo4j (needs make up)
uv run python -m adapters.contract verify T19 --write-expected   # first draft of the answer keys; then review
make verify-live [IDS="T19 T30"]      # live checks, one at a time
```

## A bundle

A bundle is a Neo4j Ontology Graph Spec document, `contracts/ontology/bundles/<bundle>.yaml`, with only the facts the core contract lacks. It is always composed with the core (graph/bundles.py).

- **Reuse core nodes; don't redefine them.** Party, Account, Payment, Device, Case, Security, Portfolio, Position, Document, Chunk, Dataset, Pipeline, Report, Team, Principal, Price and ClientAccount are core.
- **Names are global.**
  - Labels, node ids, table ids, mapping ids, tool ids and constraint names must be unique across the core and every bundle.
  - A relationship type may be reused only with identical properties, because Neo4j constraints apply per type.
  - Prefer domain-specific labels (`InsuredSite`, not `Site`).
- **Render with graph/scaffold.py.** `render(name, version, description, nodes, rels, tools)` gives every node the envelope, an optional `scope`, a KEY on (tenant, id), a run index, a table and a seed mapping. Every relationship gets the envelope, a KEY, a table with `fromId`/`toId` and a mapping. The YAML is the source of truth afterwards.
- **Tools** are CANONICAL_READ_QUERY with explicit parameters, normally `tenant`, `asOf` and `scopes` (LIST<STRING>) plus the question's own parameters.
  - Every node and relationship on a path must be in force at asOf: `x.effectiveFrom <= datetime($asOf) AND (x.effectiveTo IS NULL OR x.effectiveTo > datetime($asOf))`.
  - Every node must be visible: `x.scope IS NULL OR x.scope IN $scopes`.
  - Bound every variable-length pattern.
- **Fixtures** live in `seed/fixtures/bundles/<bundle>/`, in the formats the README's bundle table names. Ids carry a bundle prefix (`OS-PAY` for operations) so they never collide with the reference run (`demo42`) or other bundles.
- **The loader**, `jobs/scenarios/<bundle>.py`, defines `prepare(fixtures, run)`. It turns the sources into rows of the bundle's tables with `harness.rows(bundle, table, records)`, which uses the ontology's column order and CSV string semantics.
  - Reuse an adapter's parser wherever the format has one: the operations bundle reads its traces through T30.
  - The harness resets `s-<bundle>`, applies the core's and the bundle's constraints and loads through the composed seed mappings, in one transaction. All of this happens in the local `scenarios` database, never the main database (`neo4j`).

## A scenario comparator

Each scenario needs four things:
- a catalog entry in `contracts/scenarios.yaml`
- a comparator in `jobs/scenarios/<bundle>.py` (`COMPARATORS["S28"] = Comparator(...)`)
- an answer key in `seed/answers/scenarios/S28.json`
- its fixtures

**The comparator:**
- `graph(ctx, params)` answers the README question through canonical tools only (`ctx.tool(...)`). It may reshape tool output, but must not query Neo4j any other way.
- `baseline(tables, params)` answers the same question the way the README's Compare line says the incumbent does. Examples: exact-ID matching, zone-only inventory, ticker search, list screening, a flat export. It works in Python over the same source rows.
  - Apply the persona's scopes in the baseline too, unless the incumbent really has no access control. If it doesn't, say so in the method note.
- `compare(cases)` is optional. It computes the README Compare metric, such as missed impacted services or verified exceptions found. Without it, the comparison counts the cases each method gets right.

**The answer key** has exactly four cases, following the README: "a positive example, a near miss, an out-of-time example and a restricted example".
- Each case has `params`, `truth` (the verified correct answer), `graph`, `baseline` and `why`.
- Write it from the fixture's design before running anything. If the run disagrees, find out which side is wrong; don't copy the output.
- The baseline may be right on some cases. Report that honestly; it is a finding.
- The **restricted** case passes scopes the persona lacks. The answer must not reveal the restricted record, not even as a count.
- The **out-of-time** case puts a fact after asOf (or ended before it), which must not count.

After building, set the catalog entry's `status: fixture only`, `requiredAdapters` (adapters whose parser or effect the bundle loader or comparator really uses) and `optionalAdapters` (the rest of the README stack). The catalog check enforces the rest.

```
make scenario SCENARIO=S28        # load the bundle, run the comparator, evidence/scenarios/S28.json
make scenario BUNDLE=operations
make scenarios-check              # bundles compose; catalog agrees with the README; built scenarios are complete
```
