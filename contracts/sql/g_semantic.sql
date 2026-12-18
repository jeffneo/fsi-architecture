-- Architecture G staging for the external metric (adapters/T82_ossie/metric.py). Not applied at container start: metric.py
-- runs this inside one transaction, loads the rows, runs the SQL MetricFlow generated from the Ossie semantic model,
-- and rolls the transaction back, so nothing persists. Table and column names are the semantic model's dataset
-- sources and field expressions (contracts/ossie/cf-holdings.v*.semantic_model.yaml). The issuer_group_v* views are
-- generated per definition by the T82 bridge (bridge.issuer_group_view) and created after this file.

CREATE SCHEMA g_semantic;

-- The holdings of one portfolio snapshot (seed/out/<run>: positions, securities for the issuer, snapshots for the
-- publication date), as known at asOf.
CREATE TABLE g_semantic.positions (
  tenant             text    NOT NULL,
  source             text    NOT NULL,
  source_id          text    NOT NULL,
  record_version     integer NOT NULL CHECK (record_version >= 1),
  position_id        text    PRIMARY KEY,
  portfolio_id       text    NOT NULL,
  security_id        text    NOT NULL,
  issuer_id          text,
  snapshot_id        text    NOT NULL,
  market_value_minor bigint  NOT NULL,
  currency           char(3) NOT NULL,
  published_at       date    NOT NULL
);

-- The current version of every ownership link as of asOf, from the architecture B system of record (public.ownership):
-- the latest version observed by asOf, effective at asOf.
CREATE TABLE g_semantic.ownership_asof (
  tenant           text    NOT NULL,
  source           text    NOT NULL,
  link_id          text    PRIMARY KEY,
  record_version   integer NOT NULL,
  owner_id         text    NOT NULL,
  owned_id         text    NOT NULL,
  stake_bps        integer NOT NULL CHECK (stake_bps BETWEEN 0 AND 10000),
  verified_control boolean NOT NULL,
  doc_id           text
);

-- MetricFlow requires a day time spine even when no query groups by time.
CREATE TABLE g_semantic.time_spine (date_day date PRIMARY KEY);
