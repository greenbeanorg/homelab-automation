#!/usr/bin/env bash
# Restore the dump into the empty xwiki database, then compare the rows in every
# table with the rows the dump holds. Prints the number of documents.
# Run as root on the test VM.
set -euo pipefail
dump=$1
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd /

query() { runuser -u postgres -- psql -v ON_ERROR_STOP=1 -d xwiki -Atc "$1"; }

# One transaction: it all lands or none of it does.
runuser -u postgres -- pg_restore --exit-on-error --single-transaction -d xwiki <"$dump"

# In a dump each row is one line between "COPY <table> ... FROM stdin;" and "\."
pg_restore -a -f - "$dump" | awk '
  !table && /^COPY .* FROM stdin;$/ { table = $2; rows = 0; next }
  table && $0 == "\\." { print table, rows; table = ""; next }
  table { rows++ }
' | LC_ALL=C sort >"$work/dump"

tables=$(query "select schemaname || '.' || tablename from pg_tables
  where schemaname not in ('pg_catalog', 'information_schema')")
for table in $tables; do
  echo "$table $(query "select count(*) from $table")"
done | LC_ALL=C sort >"$work/database"

if ! diff "$work/dump" "$work/database" >&2; then
  echo "Row counts differ (< dump, > restored database)" >&2
  exit 1
fi
documents=$(awk '$1 == "public.xwikidoc" { print $2 }' "$work/dump")
if [ "${documents:-0}" -eq 0 ]; then
  echo "The dump holds no documents" >&2
  exit 1
fi
echo "$documents"
