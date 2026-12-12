-- Undo 20261213000200_radar_raw_market.sql (phase 2b raw-market tables). Run after the 300 rollback.
-- DESTROYS any raw trades / pool snapshots / daily bars in these tables: take a backup first
-- (tools/db_backup.sh). Then: delete from supabase_migrations.schema_migrations where version = '20261213000200';

drop function if exists ops.ensure_month_partitions(date, integer);
drop table if exists analytics.wallet_daily_activity;
drop view if exists core.daily_bars_current;
drop table if exists core.daily_bars, core.assets, core.trades, core.wallets, core.pool_snapshots, core.pools;
