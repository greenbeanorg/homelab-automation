#!/usr/bin/env bash
# public-sync.sh - copy the public greenbean.org names from afraid.org into ns1 (hourly).
#
# Runs `dns/pdns-sync.py --apply public dns/public-names.txt`. pdns-sync changes nothing
# if a public lookup fails, and exits 1 on a CONFLICT (a record it does not own
# disagrees). Its output goes to the journal and, as the ping body, to healthchecks.io,
# so the event log there shows each run's summary; a non-zero exit pings /fail.
set -uo pipefail

REPO=$(dirname "$(dirname "$(readlink -f "$0")")")
HC_URL_FILE=${PUBLIC_SYNC_HC_URL_FILE:-$HOME/.config/public-sync/healthchecks-url}

hc() {   # hc SUFFIX [BODY]
  [ -r "$HC_URL_FILE" ] || return 0
  printf '%s' "${2:-}" | head -c 10000 \
    | curl -fsS -m 10 --retry 3 -o /dev/null --data-binary @- "$(cat "$HC_URL_FILE")$1" \
    || echo "warning: healthchecks ping $1 failed"
}

hc /start
cd "$REPO" || { hc /fail "cannot cd to $REPO"; exit 1; }
out=$(python3 dns/pdns-sync.py --apply public dns/public-names.txt 2>&1)
rc=$?
printf '%s\n' "$out"
if [ "$rc" -eq 0 ]; then hc "" "$out"; else hc /fail "$out"; fi
exit "$rc"
