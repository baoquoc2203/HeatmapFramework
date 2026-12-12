#!/bin/sh
# Robinhood Radar database restore: put the DATA of a tools/db_backup.sh dump back into a database whose schema
# was created by the migrations (supabase db push), with the Radar tables still empty.
#
#   RADAR_ADMIN_DB_URL=... tools/db_restore.sh /path/to/radar_YYYYMMDDTHHMMSSZ.dump
#
# Steps it takes: verify the .sha256 file; refuse if any Radar snapshot already exists; restore table data in
# one transaction (all or nothing), skipping the two seed tables the migration already filled. Afterwards run
#   RADAR_DB_URL=<ingest url> python3 tools/radar_db.py reconcile
# which must report 0 mismatches.
set -eu
file=${1:?usage: tools/db_restore.sh /path/to/radar_....dump}
: "${RADAR_ADMIN_DB_URL:?set RADAR_ADMIN_DB_URL in the environment (owner connection string)}"
dir=$(cd "$(dirname "$file")" && pwd -P); base=$(basename "$file")
if [ -f "$dir/$base.sha256" ]; then
  if command -v sha256sum >/dev/null 2>&1; then (cd "$dir" && sha256sum -c "$base.sha256")
  else (cd "$dir" && shasum -a 256 -c "$base.sha256"); fi
else
  echo "No $base.sha256 next to the dump; refusing to restore an unverified file." >&2; exit 2
fi
n=$(psql "$RADAR_ADMIN_DB_URL" -tA -v ON_ERROR_STOP=1 -c "select count(*) from signals.signal_snapshots")
if [ "$n" != "0" ]; then
  echo "Refusing: the target already holds $n snapshot(s). Restore only into empty Radar tables." >&2; exit 2
fi
list=$(mktemp); trap 'rm -f "$list"' EXIT
# data in foreign-key order (pg_restore follows the list's order; its own order is alphabetical by schema)
pg_restore --list "$dir/$base" | grep -v -E 'TABLE DATA (ops data_sources|core chains) ' | awk '
BEGIN {
  n = split("ops ingest_runs|ops raw_payloads|ops ingest_cursors|ops dq_checks|ops notifications_sent|ops api_quota|" \
            "core tokens|core token_external_ids|core universe_membership|core pools|core pool_snapshots|core wallets|" \
            "core trades|core assets|core daily_bars|signals rule_sets|signals signal_snapshots|signals signal_states|" \
            "signals signal_events|signals signal_outcomes|signals btc_context|signals breakout_events|signals scan_notes|" \
            "signals backtest_runs|signals backtest_results|analytics flow_basket|analytics flow_daily|" \
            "analytics wallet_rank_snapshots|analytics wallet_daily_activity", o, "|")
  for (i = 1; i <= n; i++) rank[o[i]] = i
}
/^;/ { next }
/ TABLE DATA / {
  match($0, / TABLE DATA [^ ]+ [^ ]+ /); k = substr($0, RSTART + 12, RLENGTH - 13)
  printf "%04d %s\n", (k in rank) ? rank[k] : 900, $0; next
}
{ printf "0000 %s\n", $0 }' | sort -s -k1,1n | cut -c6- > "$list"
pg_restore --dbname="$RADAR_ADMIN_DB_URL" --data-only --no-owner --single-transaction --exit-on-error -L "$list" "$dir/$base"
psql "$RADAR_ADMIN_DB_URL" -tA -c "select 'restored snapshots: ' || count(*) from signals.signal_snapshots"
