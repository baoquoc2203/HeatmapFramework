-- Robinhood Radar database — 2/3: raw market data (phase 2b). Tables only; nothing fills them yet.
--
-- The collector for these tables is not built: its on-chain source (a Robinhood Chain RPC) is not verified,
-- and storing raw trades needs the paid plan (docs/db/02_ARCHITECTURE.md §8). The tables exist so the schema
-- is complete and the collector can be added without another design round.
-- Rollback: supabase/rollback/20261213000200_radar_raw_market.down.sql

create table core.pools (
  pool_id        bigint generated always as identity primary key,
  chain_code     text not null references core.chains,
  address        text not null check (address ~ '^0x[0-9a-f]{40}$'),
  dex            text not null,
  base_token_id  bigint not null references core.tokens,
  quote_token_id bigint not null references core.tokens,
  fee_bps        integer,
  created_block  bigint,
  created_at     timestamptz,
  ingest_run_id  bigint not null references ops.ingest_runs,
  unique (chain_code, address)
);
create index pools_base on core.pools (base_token_id);

create table core.pool_snapshots (
  pool_id        bigint not null references core.pools,
  observed_at    timestamptz not null,
  source_id      smallint not null references ops.data_sources,
  price_usd      numeric,
  liquidity_usd  numeric,
  fdv_usd        numeric,
  volume_24h_usd numeric,
  tx_24h         integer,
  ingest_run_id  bigint not null references ops.ingest_runs,
  primary key (pool_id, observed_at, source_id)
) partition by range (observed_at);

create table core.wallets (
  wallet_id  bigint generated always as identity primary key,
  chain_code text not null references core.chains,
  address    text not null check (address ~ '^0x[0-9a-f]{40}$'),
  unique (chain_code, address)
);

create table core.trades (
  chain_code    text not null references core.chains,
  block_time    timestamptz not null,
  tx_hash       text not null check (tx_hash ~ '^0x[0-9a-f]{64}$'),
  log_index     integer not null check (log_index >= 0),
  block_number  bigint not null,
  pool_id       bigint not null references core.pools,
  wallet_id     bigint references core.wallets,
  side          text not null check (side in ('buy', 'sell')),
  amount_base   numeric not null check (amount_base >= 0),
  amount_quote  numeric not null check (amount_quote >= 0),
  amount_usd    numeric,
  price_usd     numeric,
  source_id     smallint not null references ops.data_sources,
  ingest_run_id bigint not null references ops.ingest_runs,
  primary key (chain_code, tx_hash, log_index, block_time)
) partition by range (block_time);
create index trades_pool_time on core.trades (pool_id, block_time);
create index trades_wallet_time on core.trades (wallet_id, block_time);
comment on table core.trades is 'Key (chain, tx_hash, log_index): a re-poll cannot duplicate a swap. Sources without log_index must not write here.';

create table core.assets (
  asset_id bigint generated always as identity primary key,
  code     text not null unique,
  token_id bigint unique references core.tokens
);

create table core.daily_bars (
  asset_id      bigint not null references core.assets,
  trade_day     date not null,
  source_id     smallint not null references ops.data_sources,
  revision      smallint not null default 1 check (revision >= 1),
  open          numeric,
  high          numeric,
  low           numeric,
  close         numeric not null check (close > 0),
  volume_usd    numeric,
  is_settled    boolean not null,
  flags         text[] not null default '{}',
  ingest_run_id bigint not null references ops.ingest_runs,
  primary key (asset_id, trade_day, source_id, revision),
  check (high is null or low is null or high >= low)
);

create view core.daily_bars_current as
  select distinct on (asset_id, trade_day, source_id) *
  from core.daily_bars
  order by asset_id, trade_day, source_id, revision desc;

create table analytics.wallet_daily_activity (
  trade_day       date not null,
  token_id        bigint not null references core.tokens,
  wallet_id       bigint not null references core.wallets,
  buy_usd         numeric not null default 0,
  sell_usd        numeric not null default 0,
  n_buys          integer not null default 0,
  n_sells         integer not null default 0,
  computed_run_id bigint not null references ops.ingest_runs,
  primary key (trade_day, token_id, wallet_id)
);

-- Monthly partitions, created ahead by the collector (or by hand) with ops.ensure_month_partitions.
create function ops.ensure_month_partitions(p_from date, p_months integer)
returns integer
language plpgsql
set search_path = ''
as $$
declare
  m date;
  n integer := 0;
  t text;
begin
  for i in 0 .. p_months - 1 loop
    m := (date_trunc('month', p_from) + make_interval(months => i))::date;
    foreach t in array array['trades', 'pool_snapshots'] loop
      if to_regclass(format('core.%I', t || '_' || to_char(m, 'YYYY_MM'))) is null then
        execute format('create table core.%I partition of core.%I for values from (%L) to (%L)',
                       t || '_' || to_char(m, 'YYYY_MM'), t, m, (m + interval '1 month')::date);
        execute format('alter table core.%I enable row level security', t || '_' || to_char(m, 'YYYY_MM'));
        n := n + 1;
      end if;
    end loop;
  end loop;
  return n;
end
$$;
