-- Architecture B system of record (PostgreSQL 18). Applied by the cf-postgres container on first start
-- (deploy/docker-compose.yml mounts this file into /docker-entrypoint-initdb.d).
-- Every table carries the record envelope (docs/adr/002). Corrections and deletions insert a new version; rows are never
-- updated in place. `run` marks the synthetic namespace so `make reset RUN=…` can remove exactly one run.
-- adapters/T07_postgresql/sync.py maps these rows to the ontology tables parties, accounts, holds and ownership.

CREATE TABLE party (
  tenant          text        NOT NULL,
  source          text        NOT NULL DEFAULT 'registry',
  party_id        text        NOT NULL,
  version         integer     NOT NULL CHECK (version >= 1),
  name            text        NOT NULL,
  party_type      text        NOT NULL CHECK (party_type IN ('Company', 'Person')),
  observed_at     timestamptz NOT NULL,
  effective_from  timestamptz NOT NULL,
  effective_to    timestamptz,
  run             text        NOT NULL,
  PRIMARY KEY (tenant, party_id, version)
);

CREATE TABLE account (
  tenant          text        NOT NULL,
  source          text        NOT NULL DEFAULT 'ledger',
  account_id      text        NOT NULL,
  version         integer     NOT NULL CHECK (version >= 1),
  observed_at     timestamptz NOT NULL,
  effective_from  timestamptz NOT NULL,
  effective_to    timestamptz,
  run             text        NOT NULL,
  PRIMARY KEY (tenant, account_id, version)
);

CREATE TABLE account_holder (
  tenant          text        NOT NULL,
  source          text        NOT NULL DEFAULT 'kyc',
  party_id        text        NOT NULL,
  account_id      text        NOT NULL,
  version         integer     NOT NULL CHECK (version >= 1),
  observed_at     timestamptz NOT NULL,
  effective_from  timestamptz NOT NULL,
  effective_to    timestamptz,
  run             text        NOT NULL,
  PRIMARY KEY (tenant, party_id, account_id, version)
);

CREATE TABLE ownership (
  tenant            text        NOT NULL,
  source            text        NOT NULL DEFAULT 'registry',
  owner_id          text        NOT NULL,
  owned_id          text        NOT NULL,
  version           integer     NOT NULL CHECK (version >= 1),
  stake_bps         integer     NOT NULL CHECK (stake_bps BETWEEN 0 AND 10000),
  verified_control  boolean     NOT NULL,
  doc_id            text,
  doc_chunk_id      text,
  supersedes_doc_id text,
  observed_at       timestamptz NOT NULL,
  effective_from    timestamptz NOT NULL,
  effective_to      timestamptz,
  run               text        NOT NULL,
  PRIMARY KEY (tenant, owner_id, owned_id, version)
);
CREATE INDEX ownership_owned ON ownership (tenant, owned_id);

-- Transactional outbox: written in the same transaction as the source change. The payload is the ontology event
-- (graph/sink.py): {"table": …, envelope and columns}. Read locally by the outbox poller, or relayed to Kafka (T07).
CREATE TABLE outbox (
  outbox_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant          text        NOT NULL,
  aggregate_type  text        NOT NULL,
  aggregate_id    text        NOT NULL,
  version         integer     NOT NULL,
  event_type      text        NOT NULL,
  payload         jsonb       NOT NULL,
  run             text        NOT NULL,
  created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX outbox_run ON outbox (run, outbox_id);

-- Entity resolution review queue. Candidates are never merged automatically; a reviewer decides.
CREATE TABLE party_review (
  tenant          text        NOT NULL,
  name_key        text        NOT NULL,
  party_ids       text[]      NOT NULL,
  reason          text        NOT NULL CHECK (reason IN ('duplicate-name')),
  status          text        NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'distinct', 'merged')),
  run             text        NOT NULL,
  created_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant, name_key, run)
);
