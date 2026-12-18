# Business definitions as Apache Ossie documents (reference architecture G, T82)

Two versions of one business definition, `cf-control`: what *control* means when ownership chains decide group
exposure. Each version is three Ossie documents.

| Version | Status | Control on one hop | Documents |
| --- | --- | --- | --- |
| `cf-control@1` | approved (role:chief-data-officer) | a verified-control assertion; stakes alone never imply control | `cf-control.v1.ontology.yaml`, `cf-holdings.v1.semantic_model.yaml`, `cf-control.v1.mapping.yaml` |
| `cf-control@2` | proposed (role:head-of-portfolio-risk) | a stake above 5000 bps, verified or not; a policy choice, not evidence of legal control | `cf-control.v2.ontology.yaml`, `cf-holdings.v2.semantic_model.yaml`, `cf-control.v2.mapping.yaml` |

The versions differ only in `Party.controls` (its `derived_by`), the semantic model's `ownership.controls` field and
the group view it reads (`issuer_group_v1` or `_v2`), plus names, annotations and descriptions.
`tests/unit/test_scene_g.py` holds them to that.

## Pin

Ossie is incubating and its schema is still changing. Everything here is pinned to one commit.

- **Spec 0.3.0.dev0:** `apache/ossie@42f87adcb25d1d45417c55c31ff4f464035860f3`. The schemas are vendored in `schema/`
  (`ontology.json`, `mapping.json`, `ossie-schema.json`). At this commit the ontology root is `ontology:` and each
  component names itself with `concept:`. Later main-branch commits rename these.
- **Converter:** `apache/ossie-converters@a94596d9cb781982a703653e147dc1af58a6fcb5`, package `apache-ossie-dbt`
  0.2.0.dev0 (MetricFlow 0.214). Its `ossie` submodule is the spec commit above, and it brings the Ossie Python SDK.
  The project's `ossie` extra installs it from git, because Ossie is not on PyPI.
  - The SDK at this commit has no standalone mapping-document model. Each concept mapping is checked with
    `OssieConceptMapping`, and the document envelope with the vendored `mapping.json`.

To move the pin:

1. Re-vendor the schemas.
2. Update `PIN` in `adapters/T82_ossie/documents.py` and the `[tool.uv.sources]` revision in `pyproject.toml`.
3. Run `make ossie-validate`, `make contracts` and the architecture G tests.

## What reads these documents

- **`adapters/T82_ossie`:**
  - `documents.py` validates the documents.
  - `rules.py` reads the control rule. Two forms are supported; any other is refused.
  - `bridge.py` writes one Neo4j Ontology Graph Spec document per version (`graph/generated/ontology/`), round-trips
    it, and writes `graph/generated/definitions.json`.
  - `make contracts` runs the bridge.
- **The seed** loads each version as an `OntologyVersion` node with its rule, status and content hash.
- **The main contract's tools** (`ownership_paths`, `position_group_assignments`, `group_exposure`) take a
  `definitionId` and apply that definition's rule. They are not edited per version.
- **The gateway (persona portfolio_risk) and the services** state the definition every answer used.
  - `GET /ontology/diff` compares two versions.
  - A definition the gateway cannot find is refused (404). One whose content hash differs from these documents is
    refused too (409).
- **`adapters/T82_ossie/metric.py`** sends the semantic model through the dbt MetricFlow converter. It computes the
  group exposure metric in PostgreSQL, outside Neo4j (`make metric-external`).

## Lossy conversions

Every step that drops something is reported as an exclusion, never silently.

- **Toward the graph:**
  - Multiplicities and value-type `requires` are documented, not enforced.
  - Derived relationships other than `Party.controls` are implemented by the canonical query, not translated.
  - `Security.issued_by` has no dataset row that identifies the link.
  - Verbalizations are dropped.
  - The DBT nonportable extensions (time spine, aggregation time dimension) are carried only for MetricFlow.
- **Through the converter:** at this pin, the converter reports no issues for these models.
  - The metric has no disputed weight and no review status.
  - The graph flags those, and `metric.py` lists both as exclusions.
