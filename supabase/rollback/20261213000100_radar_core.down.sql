-- Undo 20261213000100_radar_core.sql: drops the five Radar schemas and everything in them.
-- DESTROYS all loaded snapshots. Take a backup first (tools/db_backup.sh); the public feed history can be
-- rebuilt from git with tools/db_backfill.py. Run after the 200 and 300 rollbacks, then:
--   delete from supabase_migrations.schema_migrations where version = '20261213000100';

drop schema if exists api cascade;
drop schema if exists analytics cascade;
drop schema if exists signals cascade;
drop schema if exists core cascade;
drop schema if exists ops cascade;
