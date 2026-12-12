-- Robinhood Radar database — 1/3: schemas, provenance, entities, the analysis output of every close.
--
-- Design: docs/db/02_ARCHITECTURE.md, docs/db/03_SCHEMA.md. Rollback: supabase/rollback/20261213000100_radar_core.down.sql
--
-- Rules this schema enforces:
--   * Nothing loaded is ever updated or deleted by the pipeline. A corrected close is a new revision.
--   * Every loaded row points to an ingest run (source, time, git commit).
--   * Natural keys are UNIQUE, so loading the same feed twice inserts nothing.
--   * The database stores what the analysis published. It never recomputes a signal.
--   * Text fields that the feed carries verbatim (levels, details, odds …) are `json`, not `jsonb`:
--     `json` keeps the exact text and key order, so data.json can be rebuilt byte for byte.

create schema if not exists ops;
create schema if not exists core;
create schema if not exists analytics;
create schema if not exists signals;
create schema if not exists api;

comment on schema ops is 'Robinhood Radar: data sources, ingest runs, raw payloads, data-quality checks.';
comment on schema core is 'Robinhood Radar: chains, tokens and (phase 2b) raw market data.';
comment on schema analytics is 'Robinhood Radar: money-flow series and wallet rankings as each close published them.';
comment on schema signals is 'Robinhood Radar: signal snapshots, change events, outcomes, backtests.';
comment on schema api is 'Robinhood Radar: read-only views for the history API.';

-- ═══════════════════════════ ops ═══════════════════════════
create type ops.run_status as enum ('running', 'succeeded', 'failed', 'skipped');
create type ops.dq_status as enum ('pass', 'warn', 'fail');

create table ops.data_sources (
  source_id smallint primary key,
  code      text not null unique,
  kind      text not null check (kind in ('report', 'rest_api', 'rpc', 'manual')),
  base_url  text,
  notes     text
);

insert into ops.data_sources (source_id, code, kind, base_url, notes) values
  (1, 'ro_signals_page', 'report', null, 'ro-signals.html, read by tools/ro_data.js into the ro-signal-feed/1 JSON'),
  (2, 'telegram_state', 'manual', null, '.github/telegram-state.json: keys of changes already sent'),
  (3, 'coingecko', 'rest_api', 'https://api.coingecko.com/api/v3', 'phase 2b, not used yet'),
  (4, 'geckoterminal', 'rest_api', 'https://api.geckoterminal.com/api/v2', 'phase 2b, not used yet'),
  (5, 'robinhood_chain_rpc', 'rpc', null, 'phase 2b, endpoint not verified yet');

create table ops.ingest_runs (
  ingest_run_id    bigint generated always as identity primary key,
  source_id        smallint not null references ops.data_sources,
  job              text not null check (job in ('feed_load', 'backfill_git', 'state_import', 'raw_poll')),
  started_at       timestamptz not null default now(),
  finished_at      timestamptz,
  status           ops.run_status not null default 'running',
  git_commit       text check (git_commit ~ '^[0-9a-f]{40}$'),
  params           jsonb not null default '{}',
  rows_in          integer,
  rows_inserted    integer,
  rows_skipped_dup integer,
  error            text
);
create index ingest_runs_job_started on ops.ingest_runs (job, started_at desc);

create table ops.raw_payloads (
  payload_id    bigint generated always as identity primary key,
  ingest_run_id bigint not null references ops.ingest_runs,
  source_id     smallint not null references ops.data_sources,
  endpoint      text not null,
  fetched_at    timestamptz not null,
  sha256        text not null unique check (sha256 ~ '^[0-9a-f]{64}$'),
  byte_size     integer not null check (byte_size >= 0),
  body_gz       bytea not null
);

create table ops.ingest_cursors (
  source_id  smallint not null references ops.data_sources,
  stream     text not null,
  last_block bigint,
  last_time  timestamptz,
  updated_at timestamptz not null default now(),
  primary key (source_id, stream)
);

create table ops.dq_checks (
  dq_check_id   bigint generated always as identity primary key,
  ingest_run_id bigint not null references ops.ingest_runs,
  check_name    text not null,
  entity        text not null,
  status        ops.dq_status not null,
  observed      jsonb,
  expected      jsonb,
  checked_at    timestamptz not null default now()
);
create index dq_checks_status_time on ops.dq_checks (status, checked_at desc);
create index dq_checks_run on ops.dq_checks (ingest_run_id);

create table ops.notifications_sent (
  event_key     text primary key,
  channel       text not null default 'telegram',
  sent_at       timestamptz,
  ingest_run_id bigint not null references ops.ingest_runs
);
comment on column ops.notifications_sent.sent_at is 'null when imported from telegram-state.json, which records no send time';

create table ops.api_quota (
  bucket       text not null,
  window_start timestamptz not null,
  hits         integer not null default 0,
  primary key (bucket, window_start)
);

-- ═══════════════════════════ core: entities ═══════════════════════════
create table core.chains (
  chain_code   text primary key,
  evm_chain_id integer unique,
  name         text not null
);
insert into core.chains (chain_code, evm_chain_id, name) values ('robinhood', null, 'Robinhood Chain');
comment on column core.chains.evm_chain_id is 'left null until verified from an official source';

create table core.tokens (
  token_id      bigint generated always as identity primary key,
  chain_code    text not null references core.chains,
  address       text not null check (address ~ '^0x[0-9a-f]{40}$'),
  symbol        text not null,
  first_seen_on date not null,
  ingest_run_id bigint not null references ops.ingest_runs,
  unique (chain_code, address)
);
comment on column core.tokens.symbol is 'ticker as first published; later tickers stay on the snapshot rows';

create table core.token_external_ids (
  token_id    bigint not null references core.tokens,
  source_id   smallint not null references ops.data_sources,
  external_id text not null,
  primary key (source_id, external_id)
);
create index token_external_ids_token on core.token_external_ids (token_id);

create table core.universe_membership (
  token_id      bigint not null references core.tokens,
  universe      text not null,
  valid_from    date not null,
  valid_to      date,
  ingest_run_id bigint not null references ops.ingest_runs,
  primary key (token_id, universe, valid_from),
  check (valid_to is null or valid_to > valid_from)
);

-- ═══════════════════════════ signals: one snapshot per close (and revision) ═══════════════════════════
create table signals.rule_sets (
  rule_set_id bigint generated always as identity primary key,
  code        text not null,
  version     text not null,
  frozen_at   timestamptz not null,
  reference   text,
  unique (code, version)
);

create table signals.signal_snapshots (
  snapshot_id      bigint generated always as identity primary key,
  asof_day         date not null,
  revision         smallint not null default 1 check (revision >= 1),
  feed_sha256      text not null unique check (feed_sha256 ~ '^[0-9a-f]{64}$'),
  page_sha256      text check (page_sha256 ~ '^[0-9a-f]{64}$'),
  git_commit       text check (git_commit ~ '^[0-9a-f]{40}$'),
  committed_at     timestamptz,
  rule_set_id      bigint references signals.rule_sets,
  feed_schema      text not null,
  feed_source      text not null,
  asof_text        text not null,
  lead             text,
  disclaimer       text,
  lottery_note     json,
  labels           json not null,
  odds_asof        text,
  odds_window      text,
  radar_order      text[] not null,
  flow_lmi_asof    text,
  flow_days        integer not null,
  flow_first_day   text,
  flow_last_day    text,
  breakout_title   text,
  breakout_intro   text,
  breakout_asof    text,
  breakout_columns json not null,
  breakout_summary text,
  ingest_run_id    bigint not null references ops.ingest_runs,
  inserted_at      timestamptz not null default now(),
  unique (asof_day, revision)
);
comment on column signals.signal_snapshots.revision is '1 = first feed for this close; a later feed with different content for the same close = 2, 3 …';

create view signals.signal_snapshots_current as
  select distinct on (asof_day) *
  from signals.signal_snapshots
  order by asof_day, revision desc;

create table signals.signal_states (
  snapshot_id   bigint not null references signals.signal_snapshots,
  signal_id     text not null,
  sort_order    smallint not null,
  token_id      bigint references core.tokens,
  ticker        text not null,
  sub_text      text,
  group_code    text not null,
  group_label   text,
  action_code   text not null,
  action_label  text,
  action_text   text,
  is_now        boolean not null,
  waiting       json,
  event_only    boolean not null,
  price         numeric,
  change_pct    numeric,
  trigger_price numeric,
  dist_pct      numeric,
  levels        json,
  level_kill    numeric generated always as ((levels ->> 'kill')::numeric) stored,
  level_cost    numeric generated always as ((levels ->> 'cost')::numeric) stored,
  level_tp      numeric generated always as ((levels ->> 'tp')::numeric) stored,
  status_text   text,
  details       json not null,
  contract      text check (contract ~ '^0x[0-9a-fA-F]{40}$'),
  odds          json,
  liquidity     json,
  flow_state    smallint check (flow_state in (-1, 0, 1)),
  lmi_code      text,
  lmi_label     text,
  lmi_why       text,
  has_lmi       boolean not null,
  logo          text,
  primary key (snapshot_id, signal_id),
  unique (snapshot_id, sort_order)
);
comment on table signals.signal_states is 'Several signals can share one contract (re-entries) and some have no contract, so the key is the signal id, not the token.';
create index signal_states_signal on signals.signal_states (signal_id, snapshot_id);
create index signal_states_token on signals.signal_states (token_id, snapshot_id);

create table signals.signal_events (
  event_id       bigint generated always as identity primary key,
  event_key      text not null unique,
  snapshot_id    bigint not null references signals.signal_snapshots,
  prev_snapshot_id bigint not null references signals.signal_snapshots,
  asof_day       date not null,
  kind           text not null check (kind in ('NEW', 'GROUP', 'ACTION', 'NOW', 'KILL', 'FLOW', 'REMOVED', 'BTC', 'BREAKOUT')),
  subject_id     text not null,
  signal_id      text,
  token_id       bigint references core.tokens,
  from_value     text,
  to_value       text,
  price_at_event numeric
);
comment on table signals.signal_events is 'Same change detector and key format as tools/ro_notify.py; computed against the previous loaded snapshot.';
create index signal_events_token on signals.signal_events (token_id, asof_day);
create index signal_events_day on signals.signal_events (asof_day);

create table signals.signal_outcomes (
  event_id          bigint not null references signals.signal_events,
  horizon_days      smallint not null check (horizon_days > 0),
  method_version    text not null,
  start_day         date not null,
  end_day           date not null,
  price_start       numeric not null,
  price_end         numeric,
  max_favorable_pct numeric,
  max_adverse_pct   numeric,
  hit_tp            boolean,
  hit_kill          boolean,
  status            text not null check (status in ('open', 'resolved', 'void')),
  computed_run_id   bigint not null references ops.ingest_runs,
  primary key (event_id, horizon_days, method_version)
);
comment on table signals.signal_outcomes is 'Evaluation only. Nothing here feeds back into the rules.';

create table signals.btc_context (
  snapshot_id bigint primary key references signals.signal_snapshots,
  level       smallint,
  level_label text,
  price       numeric,
  levels      json,
  lv_alarm    numeric generated always as ((levels ->> 'alarm')::numeric) stored,
  lv_neutral  numeric generated always as ((levels ->> 'neutral')::numeric) stored,
  lv_support  numeric generated always as ((levels ->> 'support')::numeric) stored,
  counts      json,
  beta        json,
  closes      json,
  why         json,
  source_text text
);

create table signals.breakout_events (
  snapshot_id bigint not null references signals.signal_snapshots,
  position    smallint not null,
  ticker      text not null,
  name        text,
  date_label  text,
  flags       text,
  contract    text check (contract ~ '^0x[0-9a-fA-F]{40}$'),
  token_id    bigint references core.tokens,
  rule_code   text not null default 'BR-001',
  cells       json not null,
  primary key (snapshot_id, position)
);
create index breakout_events_token on signals.breakout_events (token_id);

create table signals.scan_notes (
  snapshot_id bigint not null references signals.signal_snapshots,
  seq         smallint not null,
  note        text not null,
  primary key (snapshot_id, seq)
);

create table signals.backtest_runs (
  backtest_run_id bigint generated always as identity primary key,
  rule_set_id     bigint not null references signals.rule_sets,
  origin          text not null check (origin in ('imported', 'reproduced')),
  label           text not null,
  period_from     date,
  period_to       date,
  data_cutoff     date,
  universe        jsonb,
  params          jsonb not null default '{}',
  code_ref        text,
  metrics         jsonb not null,
  ingest_run_id   bigint not null references ops.ingest_runs,
  created_at      timestamptz not null default now()
);

create table signals.backtest_results (
  backtest_run_id bigint not null references signals.backtest_runs,
  seq             integer not null,
  token_id        bigint references core.tokens,
  entry_day       date,
  exit_day        date,
  entry_price     numeric,
  exit_price      numeric,
  ret_pct         numeric,
  exit_reason     text,
  primary key (backtest_run_id, seq)
);

-- ═══════════════════════════ analytics: money flow as each close published it ═══════════════════════════
create table analytics.flow_basket (
  snapshot_id   bigint not null references signals.signal_snapshots,
  position      smallint not null,
  ticker        text not null,
  token_id      bigint references core.tokens,
  flow_state    smallint check (flow_state in (-1, 0, 1)),
  has_lmi       boolean not null,
  lmi_code      text,
  lmi_label     text,
  lmi_why       text,
  lmi_metrics   json,
  large_min_usd numeric,
  whale_min_usd numeric,
  partial_days  json not null,
  from_day      integer,
  whale_marks   json,
  n_closes      integer not null,
  n_mfi         integer not null,
  n_money       integer,
  n_flow_days   integer,
  n_lmi_days    integer,
  primary key (snapshot_id, position),
  unique (snapshot_id, ticker)
);
comment on column analytics.flow_basket.n_money is 'null = the feed had money_k: null; otherwise the array length (same for n_flow_days, n_lmi_days)';

create table analytics.flow_daily (
  snapshot_id    bigint not null,
  ticker         text not null,
  day_index      smallint not null check (day_index >= 0),
  trade_day      date not null,
  close_price    numeric check (close_price > 0),
  mfi            numeric,
  has_money      boolean not null default false,
  large_buy_k    numeric,
  large_sell_k   numeric,
  whale_buy_k    numeric,
  whale_sell_k   numeric,
  flow_day       smallint check (flow_day in (-1, 0, 1)),
  lmi_day        text,
  primary key (snapshot_id, ticker, day_index),
  foreign key (snapshot_id, ticker) references analytics.flow_basket (snapshot_id, ticker)
);
comment on table analytics.flow_daily is 'One row per published day: the 90-day window is recomputed at each close, so every close keeps its own vintage. Money columns are $k, as published.';
create index flow_daily_ticker_day on analytics.flow_daily (ticker, trade_day);

create table analytics.wallet_rank_snapshots (
  snapshot_id    bigint not null,
  ticker         text not null,
  side           text not null check (side in ('top', 'bottom')),
  rank           smallint not null,
  wallet_label   text,
  net_k          numeric,
  buy_k          numeric,
  sell_k         numeric,
  avg_buy_price  numeric,
  n_days         numeric,
  multi_token    numeric,
  primary key (snapshot_id, ticker, side, rank),
  foreign key (snapshot_id, ticker) references analytics.flow_basket (snapshot_id, ticker)
);
comment on column analytics.wallet_rank_snapshots.wallet_label is 'the shortened wallet the page publishes (0x3216…f17d); full addresses are not stored';
