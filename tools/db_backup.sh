#!/bin/sh
# Robinhood Radar database backup: a pg_dump of the five Radar schemas, written OUTSIDE this public repository.
#
#   RADAR_ADMIN_DB_URL=... tools/db_backup.sh /path/to/private/backups
#
# RADAR_ADMIN_DB_URL is the owner (postgres) connection string from the Supabase dashboard (session pooler).
# Keep it in your password manager / shell only; never in a file in this repository. The ingest role cannot
# take a full dump (no sequence privileges), by design.
# pg_dump must be the same major version as the server or newer (brew install libpq, or postgresql@17).
set -eu
dest=${1:?usage: tools/db_backup.sh /path/to/private/backups}
: "${RADAR_ADMIN_DB_URL:?set RADAR_ADMIN_DB_URL in the environment (owner connection string)}"
repo=$(cd "$(dirname "$0")/.." && pwd -P)
mkdir -p "$dest"
dir=$(cd "$dest" && pwd -P)
case "$dir/" in
  "$repo"/*) echo "Refusing: $dir is inside the public repository ($repo)." >&2; exit 2 ;;
esac
ts=$(date -u +%Y%m%dT%H%M%SZ)
file="$dir/radar_$ts.dump"
umask 077
PGCONNECT_TIMEOUT=20 pg_dump --dbname="$RADAR_ADMIN_DB_URL" --format=custom --compress=9 \
  --schema=ops --schema=core --schema=analytics --schema=signals --schema=api --file="$file"
if command -v sha256sum >/dev/null 2>&1; then (cd "$dir" && sha256sum "$(basename "$file")" > "$(basename "$file").sha256")
else (cd "$dir" && shasum -a 256 "$(basename "$file")" > "$(basename "$file").sha256"); fi
entries=$(pg_restore --list "$file" | grep -c 'TABLE DATA' || true)
echo "backup: $file ($(wc -c < "$file" | tr -d ' ') bytes, $entries tables with data)"
