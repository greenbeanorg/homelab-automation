#!/usr/bin/env bash
# lab-dns.sh - add and remove Pi-hole v6 local DNS records for the Nextcloud HA lab,
# on both Pi-holes, through the Pi-hole REST API.
#
#   ./lab-dns.sh            dry run: prints what would change, changes nothing
#   ./lab-dns.sh --apply    makes the changes
#
# Needs: curl, jq. Uses the Pi-hole ADMIN password: app passwords get 403 on
# PUT/DELETE (upstream bug), and "Permit destructive actions via API" must be on.
# Password comes from PIHOLE_PW_10_79_10_250 / PIHOLE_PW_10_79_10_249 if set,
# otherwise you're prompted (never echoed, never in shell history).
set -euo pipefail

PIHOLES=(10.79.10.250 10.79.10.249)
DOMAIN=greenbean.org

# Records the lab needs: "IP short-name"
WANT=(
  "10.79.60.10 pve1"
  "10.79.60.11 pve2"
  "10.79.60.12 pve3"
  "10.79.60.15 nfs01"
  "10.79.60.16 pbs1"
  "10.79.60.20 cloud"
  "10.79.60.21 lb1"
  "10.79.60.22 lb2"
  "10.79.60.31 web1"
  "10.79.60.32 web2"
  "10.79.60.33 web3"
  "10.79.60.41 db1"
  "10.79.60.42 db2"
  "10.79.60.51 cache1"
)

# Names whose records should go (any line carrying the name or its FQDN)
REMOVE=(vcsa01 esxi01 esxi02)

APPLY=no
[[ "${1:-}" == "--apply" ]] && APPLY=yes
command -v jq >/dev/null || { echo "jq is missing: sudo apt install jq"; exit 1; }

uri() { jq -rn --arg s "$1" '$s|@uri'; }
has_name() {  # has_name <line> <name>: true if the line lists name or name.DOMAIN
  local w
  for w in ${1#* }; do [[ "$w" == "$2" || "$w" == "$2.$DOMAIN" ]] && return 0; done
  return 1
}

for ph in "${PIHOLES[@]}"; do
  echo "=== $ph ($([[ $APPLY == yes ]] && echo APPLY || echo dry run))"
  var="PIHOLE_PW_${ph//./_}"
  pw="${!var:-}"
  [[ -n "$pw" ]] || { read -rsp "Admin password for $ph: " pw; echo; }

  sid=$(curl -fsS -X POST "http://$ph/api/auth" -H 'Content-Type: application/json' \
          -d "$(jq -n --arg p "$pw" '{password:$p}')" | jq -r '.session.sid')
  unset pw
  # Pi-hole answers valid:true even for a wrong password; the real signal is sid:null
  [[ -n "$sid" && "$sid" != "null" ]] || { echo "  auth failed on $ph - skipping"; continue; }
  H=(-H "X-FTL-SID: $sid")

  mapfile -t current < <(curl -fsS "${H[@]}" "http://$ph/api/config/dns/hosts" | jq -r '.config.dns.hosts[]')

  # 1. Removals
  for name in "${REMOVE[@]}"; do
    for line in "${current[@]}"; do
      has_name "$line" "$name" || continue
      echo "  DELETE    $line"
      [[ $APPLY == yes ]] && curl -fsS -X DELETE "${H[@]}" "http://$ph/api/config/dns/hosts/$(uri "$line")" >/dev/null
    done
  done

  # 2. Additions (skip names already present; flag a name that points elsewhere)
  for want in "${WANT[@]}"; do
    ip=${want% *}; name=${want#* }
    state=add
    for line in "${current[@]}"; do
      has_name "$line" "$name" || continue
      if [[ "${line%% *}" == "$ip" ]]; then state=ok; else state="conflict: $line"; fi
      break
    done
    case "$state" in
      ok)        echo "  ok        $name.$DOMAIN -> $ip" ;;
      conflict*) echo "  CONFLICT  $name.$DOMAIN wants $ip, Pi-hole has [${state#conflict: }] - left alone" ;;
      add)
        entry="$ip $name.$DOMAIN $name"
        echo "  ADD       $entry"
        [[ $APPLY == yes ]] && curl -fsS -X PUT "${H[@]}" "http://$ph/api/config/dns/hosts/$(uri "$entry")" >/dev/null
        ;;
    esac
  done

  curl -fsS -X DELETE "${H[@]}" "http://$ph/api/auth" >/dev/null || true   # end the session
done
