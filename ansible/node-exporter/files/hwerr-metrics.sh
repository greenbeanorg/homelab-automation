#!/usr/bin/env bash
# hwerr-metrics.sh - publish rasdaemon's CPU error records for node_exporter.
# Runs from hwerr-metrics.timer. Opens the database read-only and changes no settings.
# hwerr-check.sh keeps its own state, so the two don't affect each other.
set -euo pipefail

DB=${HWERR_DB:-/var/lib/rasdaemon/ras-mc_event.db}
OUT=${HWERR_OUT:-/var/lib/node_exporter/textfile/hwerr.prom}
CPUIDLE=${HWERR_CPUIDLE:-/sys/devices/system/cpu}
# The one signature seen so far: bank 0, corrected, internal parity error.
KNOWN_BANK=0
KNOWN_STATUS=0x9000004000010005

q() { sqlite3 -readonly -cmd '.timeout 5000' "$DB" "$1"; }

total=$(q "SELECT count(*) FROM mce_record;")
# "2026-12-10 01:46:16 -0500" -> a form SQLite can turn into a Unix time
last=$(q "SELECT coalesce(max(CAST(strftime('%s', substr(timestamp,1,19)||substr(timestamp,21,3)||':'||substr(timestamp,24,2)) AS INTEGER)),0) FROM mce_record;")
unexpected=$(q "SELECT count(*) FROM mce_record WHERE bank IS NOT $KNOWN_BANK
  OR (CASE typeof(status) WHEN 'integer' THEN printf('0x%016x', status) ELSE lower(status) END) IS NOT '$KNOWN_STATUS';")
# CPUs whose deepest idle state is switched off
off=0
for d in "$CPUIDLE"/cpu[0-9]*/cpuidle; do
  [ -d "$d" ] || continue
  deepest=$(printf '%s\n' "$d"/state* | sort -V | tail -1)
  [ "$(cat "$deepest/disable")" = 0 ] || off=$((off + 1))
done

tmp=$(mktemp "$(dirname "$OUT")/.hwerr.XXXXXX")
trap 'rm -f "$tmp"' EXIT
cat > "$tmp" <<PROM
# HELP hwerr_mce_records CPU machine-check records in the rasdaemon database.
# TYPE hwerr_mce_records gauge
hwerr_mce_records $total
# HELP hwerr_mce_unexpected_records Records that don't match the known corrected parity error.
# TYPE hwerr_mce_unexpected_records gauge
hwerr_mce_unexpected_records $unexpected
# HELP hwerr_mce_last_timestamp_seconds Time of the newest record, 0 if there are none.
# TYPE hwerr_mce_last_timestamp_seconds gauge
hwerr_mce_last_timestamp_seconds $last
# HELP hwerr_deep_idle_disabled_cpus CPU threads with their deepest idle state switched off.
# TYPE hwerr_deep_idle_disabled_cpus gauge
hwerr_deep_idle_disabled_cpus $off
# HELP hwerr_last_run_timestamp_seconds When this script last finished.
# TYPE hwerr_last_run_timestamp_seconds gauge
hwerr_last_run_timestamp_seconds $(date +%s)
PROM
chmod 644 "$tmp"
mv "$tmp" "$OUT"
