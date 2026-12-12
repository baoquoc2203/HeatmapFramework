-- Undo 20261213000300_radar_access.sql: API views, rate-limit function, policies, grants, roles.
-- Data in the tables is not touched. Run as the owner (postgres), then remove the migration's row:
--   delete from supabase_migrations.schema_migrations where version = '20261213000300';
-- (supabase migration repair --status reverted 20261213000300 does the same through the CLI.)

drop view if exists api.breakouts, api.flow_series, api.signal_events, api.signal_history, api.snapshots;
drop function if exists ops.take_quota(text, integer, integer);

do $$
declare p record;
begin
  for p in
    select pol.polname, c.oid::regclass as rel
    from pg_policy pol join pg_class c on c.oid = pol.polrelid join pg_namespace n on n.oid = c.relnamespace
    where n.nspname in ('ops', 'core', 'analytics', 'signals')
      and pol.polname in ('radar_ingest_select', 'radar_ingest_insert', 'radar_ingest_close_run', 'radar_ingest_cursor')
  loop
    execute format('drop policy %I on %s', p.polname, p.rel);
  end loop;
end
$$;

do $$
declare r text;
begin
  foreach r in array array['radar_ingest', 'radar_reader'] loop
    if exists (select 1 from pg_roles where rolname = r) then
      execute format('revoke all on all tables in schema ops, core, analytics, signals, api from %I', r);
      execute format('revoke all on schema ops, core, analytics, signals, api from %I', r);
      execute format('drop role %I', r);
    end if;
  end loop;
end
$$;
