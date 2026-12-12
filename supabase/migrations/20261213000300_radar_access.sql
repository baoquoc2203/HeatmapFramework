-- Robinhood Radar database — 3/3: roles, grants, row-level security, read-only API views, rate-limit counter.
--
-- Roles (created without LOGIN; the owner turns login on in the Supabase SQL editor with a password of
-- their own, see docs/db/04_RUNBOOK.md — no password is ever written in this repository):
--   radar_ingest  the pipeline (GitHub Actions). SELECT + INSERT on the data; UPDATE only to close its own
--                 ingest run; never DELETE, TRUNCATE or DDL.
--   radar_reader  the history API (Edge Function). SELECT on the api.* views only.
-- anon / authenticated (Supabase's browser roles) get nothing: RLS is on for every table, with no policy for
-- them, and none of these schemas needs to be exposed to the Data API.
-- Rollback: supabase/rollback/20261213000300_radar_access.down.sql

do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'radar_ingest') then
    create role radar_ingest nologin noinherit;
  end if;
  if not exists (select 1 from pg_roles where rolname = 'radar_reader') then
    create role radar_reader nologin noinherit;
  end if;
end
$$;

-- Nobody but the owner by default.
revoke all on schema ops, core, analytics, signals, api from public;
revoke all on all tables in schema ops, core, analytics, signals, api from public;
revoke all on all functions in schema ops from public;
do $$
declare r text;
begin
  foreach r in array array['anon', 'authenticated'] loop
    if exists (select 1 from pg_roles where rolname = r) then
      execute format('revoke all on schema ops, core, analytics, signals, api from %I', r);
      execute format('revoke all on all tables in schema ops, core, analytics, signals, api from %I', r);
      execute format('revoke all on all functions in schema ops from %I', r);
    end if;
  end loop;
end
$$;

-- ── radar_ingest ──
grant usage on schema ops, core, analytics, signals to radar_ingest;
grant select, insert on all tables in schema ops, core, analytics, signals to radar_ingest;
grant update (finished_at, status, rows_in, rows_inserted, rows_skipped_dup, error) on ops.ingest_runs to radar_ingest;
grant update (last_block, last_time, updated_at) on ops.ingest_cursors to radar_ingest;
revoke insert on ops.data_sources, core.chains, ops.api_quota from radar_ingest;

-- ── row-level security: on for every table; policies only for the two pipeline roles ──
do $$
declare t record;
begin
  for t in
    select c.oid::regclass as rel, c.relkind
    from pg_class c join pg_namespace n on n.oid = c.relnamespace
    where n.nspname in ('ops', 'core', 'analytics', 'signals') and c.relkind in ('r', 'p')
  loop
    execute format('alter table %s enable row level security', t.rel);
    execute format('create policy radar_ingest_select on %s for select to radar_ingest using (true)', t.rel);
    execute format('create policy radar_ingest_insert on %s for insert to radar_ingest with check (true)', t.rel);
  end loop;
end
$$;
create policy radar_ingest_close_run on ops.ingest_runs for update to radar_ingest using (status = 'running') with check (true);
create policy radar_ingest_cursor on ops.ingest_cursors for update to radar_ingest using (true) with check (true);

-- ── read-only API views (owner's rights: radar_reader sees these columns and nothing else) ──
create view api.snapshots as
  select s.asof_day, s.revision,
         s.revision = max(s.revision) over (partition by s.asof_day) as is_current,
         s.feed_sha256, s.git_commit, s.committed_at, s.odds_asof, s.flow_lmi_asof,
         (select count(*) from signals.signal_states st where st.snapshot_id = s.snapshot_id) as n_signals
  from signals.signal_snapshots s;

create view api.signal_history as
  select s.asof_day, st.signal_id, st.ticker, st.sub_text, st.contract,
         st.group_code, st.group_label, st.action_code, st.action_label, st.is_now, st.event_only,
         st.price, st.change_pct, st.trigger_price, st.dist_pct, st.level_kill, st.level_cost, st.level_tp,
         st.flow_state, st.lmi_code
  from signals.signal_snapshots_current s
  join signals.signal_states st on st.snapshot_id = s.snapshot_id;

create view api.signal_events as
  select e.asof_day, e.kind, e.subject_id, e.signal_id, e.from_value, e.to_value, e.price_at_event, e.event_key
  from signals.signal_events e;

-- each ticker's money-flow series from the latest close that published it
create view api.flow_series as
  with latest as (
    select distinct on (b.ticker) b.ticker, b.snapshot_id, s.asof_day
    from analytics.flow_basket b
    join signals.signal_snapshots_current s on s.snapshot_id = b.snapshot_id
    order by b.ticker, s.asof_day desc
  )
  select l.ticker, l.asof_day as vintage, d.trade_day, d.close_price, d.mfi,
         d.large_buy_k, d.large_sell_k, d.whale_buy_k, d.whale_sell_k, d.flow_day, d.lmi_day
  from latest l
  join analytics.flow_daily d on d.snapshot_id = l.snapshot_id and d.ticker = l.ticker;

create view api.breakouts as
  select s.asof_day, b.position, b.ticker, b.name, b.date_label, b.flags, b.contract, b.rule_code, b.cells
  from signals.signal_snapshots_current s
  join signals.breakout_events b on b.snapshot_id = s.snapshot_id;

grant usage on schema api to radar_reader;
grant select on all tables in schema api to radar_reader;

-- ── rate limit for the history API: one counter per (bucket, window) ──
create function ops.take_quota(p_bucket text, p_limit integer, p_window_seconds integer)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  w timestamptz := to_timestamp(floor(extract(epoch from now()) / p_window_seconds) * p_window_seconds);
  n integer;
begin
  if p_bucket is null or length(p_bucket) > 128 or p_limit < 1 or p_window_seconds < 1 then
    return false;
  end if;
  insert into ops.api_quota as q (bucket, window_start, hits) values (p_bucket, w, 1)
  on conflict (bucket, window_start) do update set hits = q.hits + 1
  returning hits into n;
  if random() < 0.01 then
    delete from ops.api_quota where window_start < now() - interval '1 day';
  end if;
  return n <= p_limit;
end
$$;
revoke all on function ops.take_quota(text, integer, integer) from public;
grant usage on schema ops to radar_reader;
grant execute on function ops.take_quota(text, integer, integer) to radar_reader;
