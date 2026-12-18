# Connected Finance: make targets (README "Modules and execution profiles").
# Profiles: local (Neo4j, Studio, PostgreSQL, OpenFGA, gateway) and flagship (adds Kafka + Connect for architecture A and
# Trino for architecture F). DataHub is heavy and runs on demand: make datahub-up.
# Other targets from the README arrive with their phases.

PROFILE ?= local
RUN     ?= demo42
SEED    ?= 42
SCALE   ?= tiny
STREAM  ?= $(if $(filter flagship,$(PROFILE)),kafka,local)
HOLDINGS ?= $(if $(filter flagship,$(PROFILE)),spark,local)
FIXTURES ?= tiny,e-research,f-pricing,g-ontology
COMPOSE := docker compose --env-file deploy/.env -f deploy/docker-compose.yml
PY      := uv run python

.PHONY: env up down status logs cypher clean-volumes doctor validate-ontology migrate seed load reset contracts contracts-check token demo exposure-job history models \
        rag-index research-suite federate datahub-up datahub-down catalog-sync catalog-import incident-baseline \
        ossie-validate ontology-diff metric-external definition-baseline \
        console console-install console-build console-dev console-test rehearse record \
        test test-unit test-golden lint manifest-check inventory checksums verify-adapter verify-live scenario \
        scenarios-check report

# ---------- environment ----------
env:
	@sh deploy/gen-env.sh

up: env contracts-check
	@test -f gds.license || { echo "missing gds.license in repo root"; exit 1; }
	@test -f nes.license || { echo "missing nes.license in repo root"; exit 1; }
	@mkdir -p seed/out
	$(COMPOSE) up -d --wait neo4j postgres
	$(COMPOSE) up -d --wait openfga
	$(COMPOSE) up -d --build --wait retrieval
	$(COMPOSE) up -d --build --force-recreate --wait gateway
	$(COMPOSE) up -d enterprise-studio
ifeq ($(PROFILE),flagship)
	@sh deploy/kafka/fetch-connector.sh
	$(COMPOSE) --profile flagship up -d --wait kafka kafka-connect trino
	@uv run --extra kafka python -m adapters.T05_kafka.kafka setup
endif

# Dev token stub for the gateway (not an identity provider). PERSONA from contracts/access/matrix.yaml.
PERSONA ?= fraud_analyst
TENANT  ?= N
token:
	@$(PY) -m services.devtoken --persona '$(PERSONA)' --tenant '$(TENANT)'

down:
	$(COMPOSE) --profile flagship --profile datahub down

status:
	$(COMPOSE) ps -a

logs:
	$(COMPOSE) logs -f --tail=100

cypher:
	$(COMPOSE) exec neo4j sh -c 'cypher-shell -u neo4j -p "$${NEO4J_AUTH#neo4j/}"'

# Destroys the graph and Studio assets. Asks first.
clean-volumes:
	@read -p "Delete all Neo4j data volumes? [y/N] " a && [ "$$a" = y ]
	$(COMPOSE) down -v

doctor:
	@$(PY) -m graph.doctor PROFILE=$(PROFILE)

# ---------- contracts and data ----------
validate-ontology:
	@$(PY) -m graph.ontology

migrate:
	@$(PY) -m graph.migrate

# File nodes, then the PostgreSQL system of record (architecture B), then file relationships, then the event replay (architecture A).
seed: contracts-check
	@uv run $(if $(filter kafka,$(STREAM)),--extra kafka) $(if $(filter spark,$(HOLDINGS)),--extra spark) \
	  python -m seed.pipeline --run '$(RUN)' --seed '$(SEED)' --scale '$(SCALE)' --fixtures '$(FIXTURES)' \
	  --stream '$(STREAM)' --holdings '$(HOLDINGS)'

# Architecture C batch job: group exposure in Spark (decimal), hierarchy-join baseline over JDBC, explainable rows as
# Parquet and Iceberg. Needs the spark extra and a JVM 17+.
PORTFOLIO ?= FUND1
TENANT_C  ?= N
AS_OF     ?= 2026-06-01T12:00:00Z
exposure-job:
	@uv run --extra spark python -m jobs.c_exposure.job --run '$(RUN)' --tenant '$(TENANT_C)' \
	  --portfolio '$(PORTFOLIO)' --as-of '$(AS_OF)'

# Architecture D: 180 days of payment history in its own run (standard scale; MULTIPLIER scales it, large = 10), bulk-loaded
# through the ontology mappings; then features, the XGBoost pair and the PyTorch models, evaluated at a top-1%-per-day
# review budget and recorded for GET /models/compare. Needs the models extra. P7 is explained from RUN (demo42).
HISTORY_RUN ?= std42
MULTIPLIER  ?= 1
history:
	@$(PY) -m seed.pipeline --run '$(HISTORY_RUN)' --seed '$(SEED)' --scale standard --multiplier '$(MULTIPLIER)'

models:
	@uv run --extra models python -m jobs.d_lift.run --run '$(HISTORY_RUN)' --explain-run '$(RUN)'

# Architecture E: embed any chunks the seed left unembedded (make seed already does this), then run the 30-question suite
# through POST /research/ask in both retrieval modes. Any disclosure fails the target. Needs `make up`.
rag-index:
	@$(PY) -m jobs.e_rag.index --run '$(RUN)'

research-suite:
	@$(PY) -m jobs.e_rag.suite --run '$(RUN)'

# Architecture F. federate: publish the run's pricing, CRM and holdings rows to PostgreSQL and the Iceberg lake, read the
# selected rows back through one Trino query pinned to the lake snapshot, reconcile (needs PROFILE=flagship).
# datahub-up starts DataHub on the flagship Kafka (about 3 GB more memory); catalog-sync publishes the run's catalog to
# it and imports it back through GraphQL, retracting what it no longer holds and reporting coverage gaps.
# incident-baseline times the separate federated query, catalog search and entitlement checks against the gateway.
PRICE ?= PX7
federate:
	@$(PY) -m adapters.T77_trino.federation federate --run '$(RUN)'

datahub-up:
	$(COMPOSE) --profile flagship --profile datahub up -d --wait kafka datahub-gms

datahub-down:
	$(COMPOSE) --profile flagship --profile datahub stop datahub-gms datahub-search datahub-mysql

catalog-sync:
	@$(PY) -m adapters.T79_datahub.catalog sync --run '$(RUN)'

catalog-import:
	@$(PY) -m adapters.T79_datahub.catalog import --run '$(RUN)'

incident-baseline:
	@$(PY) -m jobs.f_impact.baseline --run '$(RUN)' --price '$(PRICE)'

# make demo SCENE=X runs reference architecture X against the reference run: its question, the baseline's answer and
# the graph's answer (read-only; make seed first).
SCENE ?= A
demo:
	@$(PY) -m services.demo --scene '$(SCENE)' --run '$(RUN)'

# Architecture G: business definitions of control as Apache Ossie documents (contracts/ossie), bridged to the graph contract
# by T82 (make contracts). ossie-validate adds the pinned Ossie SDK's check; metric-external computes the group
# exposure metric outside Neo4j through the dbt MetricFlow converter (ossie extra); definition-baseline makes the same
# change by hand in a SQL view, a BI metric and a Cypher query. The figures move as of June 3 only after the B correction.
DEF_FROM ?= cf-control@1
DEF_TO   ?= cf-control@2
AS_OF_G  ?= 2026-06-03T00:00:00Z
ossie-validate:
	@uv run --extra ossie python -m adapters.T82_ossie.documents --sdk

ontology-diff:
	@$(PY) -m services.ontology_diff --from '$(DEF_FROM)' --to '$(DEF_TO)' --as-of '$(AS_OF_G)'

metric-external:
	@uv run --extra ossie python -m adapters.T82_ossie.metric --run '$(RUN)' --as-of '$(AS_OF_G)'

definition-baseline:
	@$(PY) -m jobs.g_definition.baseline --run '$(RUN)' --as-of '$(AS_OF_G)'

# ---------- analyst console (Phase 7) ----------
# The analyst console (console/, React + NVL) is served by the console service on 127.0.0.1:$(PRESENTER_PORT).
# make console opens on an architecture: make console SCENE=C. make rehearse is the end-to-end verification: it walks
# the guided walkthrough against the live systems, checks every step's expected figures, injects the failures, checks
# recovery and the reset, then stores a recorded run (NO_RECORD=1 skips it). make record stores the recorded run only.
PRESENTER_PORT ?= 8089
console-install:
	@cd console && npm ci --no-audit --no-fund

console-build: $(if $(wildcard console/node_modules),,console-install)
	@cd console && npm run build

console-dev:
	@echo "Vite on http://127.0.0.1:5173 proxies /api and /presenter to 127.0.0.1:$(PRESENTER_PORT); run make console in another shell."
	@cd console && npm run dev

console-test: $(if $(wildcard console/node_modules),,console-install)
	@cd console && npm run typecheck && npm test

console: $(if $(wildcard console/dist/index.html),,console-build)
	@echo "Analyst console: http://127.0.0.1:$(PRESENTER_PORT)/#/scene/$(SCENE)"
	@PRESENTER_PORT=$(PRESENTER_PORT) $(PY) -m services.presenter.server --run '$(RUN)'

rehearse:
	@$(PY) -m services.presenter.rehearse --run '$(RUN)' $(if $(NO_RECORD),--no-record,)

record:
	@$(PY) -m services.presenter.record --run '$(RUN)'

contracts:
	@$(PY) -m graph.contract --write

contracts-check:
	@$(PY) -m graph.contract --check

reset:
	@test -n "$(RUN)" || { echo "RUN is required, e.g. make reset RUN=demo42"; exit 2; }
	@$(PY) -m graph.reset --run '$(RUN)'
	@$(PY) -m adapters.T07_postgresql.sync reset --run '$(RUN)' >/dev/null && echo "T07: source rows for $(RUN) deleted"
	@$(PY) -m adapters.T80_openfga.fga reset --run '$(RUN)' >/dev/null && echo "T80: OpenFGA stores for $(RUN) deleted"
	@$(PY) -m adapters.T79_datahub.catalog reset --run '$(RUN)' >/dev/null 2>&1 \
	  && echo "T79: DataHub entities for $(RUN) deleted" || echo "T79: DataHub not running; nothing deleted"

# Regenerate the committed seed checksums after a deliberate fixture or generator change.
checksums:
	@$(PY) -c "import json; from seed import generate; \
	  open('seed/checksums/tiny-demo42.json','w').write(json.dumps(generate.generate('demo42', write=False), indent=2)+'\n')"
	@echo "Updated seed/checksums/tiny-demo42.json; review the diff before committing."

manifest-check:
	@$(PY) -m adapters.tools.manifest check

inventory:
	@$(PY) -m adapters.tools.manifest inventory

# ---------- extension matrix (Phase 8, docs/adr/006) ----------
# verify-adapter: the adapter's contract (fixtures, answer keys, ontology check); LIVE=1 adds the live check against
# the real product (containers from adapters/<id>/live/compose.yml, started and removed one at a time). Adapters built
# in architectures A–G run their own tests. verify-live: every adapter with a live check (or IDS="T19 T30").
verify-adapter:
	@test -n "$(ID)" || { echo "ID is required, e.g. make verify-adapter ID=T30 [LIVE=1]"; exit 2; }
	@$(PY) -m adapters.contract verify '$(ID)' $(if $(LIVE),--live,) $(if $(APPLY),--apply,)

verify-live:
	@$(PY) -m adapters.contract live $(IDS)

# Further reference scenarios on Neo4j: load a bundle into its run (s-<bundle>) and run its comparators against the answer
# keys. make scenario SCENARIO=S28 | BUNDLE=operations | (all built scenarios).
scenario:
	@$(PY) -m jobs.scenarios run $(if $(SCENARIO),--scenario '$(SCENARIO)',) $(if $(BUNDLE),--bundle '$(BUNDLE)',)

scenarios-check:
	@$(PY) -m graph.bundles --check
	@$(PY) -m jobs.scenarios.catalog check

# Fixture and live coverage, reported separately (README M8): evidence/coverage.json. Manifest statuses come from
# the contract evidence first (docs/adr/006).
report:
	@$(PY) -m adapters.tools.manifest contracts
	@$(PY) -m adapters.tools.manifest check
	@$(PY) -m adapters.tools.manifest inventory
	@$(PY) -m adapters.contract report

# ---------- quality ----------
lint:
	@uv run ruff check .

test-unit:
	@uv run pytest -q -m "not neo4j"

test-golden:
	@uv run pytest -q tests/golden -rs

test: lint
	@uv run pytest -q
