#!/usr/bin/env bash
# drift-check.sh - does NetBox still match reality? (daily)
#
# Compares NetBox with network.yml, hosts.yml, cables.yml, the Ansible inventories and the
# live Proxmox hosts. Anything new, missing, moved, renamed or in conflict fails the run.
# Guests that were only started or stopped are recorded in NetBox and don't.
# Proxmox hosts listed under off_on_purpose in hosts.yml are skipped while they are off.
# It never fixes drift: decide which side is right, then change that side.
#
# Not covered: the router's and switches' own settings, and addresses of guests without a
# guest agent.
#
# The output goes to the journal and, as the ping body, to healthchecks.io.
set -uo pipefail

DIR=$(dirname "$(readlink -f "$0")")
HC_URL_FILE=${NETBOX_DRIFT_HC_URL_FILE:-$HOME/.config/netbox-drift/healthchecks-url}

hc() {   # hc SUFFIX [BODY]
  [ -r "$HC_URL_FILE" ] || return 0
  printf '%s' "${2:-}" | head -c 10000 \
    | curl -fsS -m 10 --retry 3 -o /dev/null --data-binary @- "$(cat "$HC_URL_FILE")$1" \
    || echo "warning: healthchecks ping $1 failed"
}

hc /start
rc=0 out=
for loader in load-network load-hosts load-cables; do
  part=$(python3 "$DIR/$loader.py" --check 2>&1) || rc=1
  out+="== $loader"$'\n'"$part"$'\n'
done
skipped=$(sed -n 's/^SKIPPED \([^ ]*\): off on purpose.*/\1/p' <<<"$out" | paste -sd' ')
if [ "$rc" -eq 0 ]; then out="OK: NetBox matches${skipped:+ (skipped: $skipped)}"$'\n'"$out"; else out="DRIFT or error"$'\n'"$out"; fi
printf '%s' "$out"
if [ "$rc" -eq 0 ]; then hc "" "$out"; else hc /fail "$out"; fi
exit "$rc"
