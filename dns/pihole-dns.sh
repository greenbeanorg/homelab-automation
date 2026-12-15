#!/usr/bin/env bash
# pihole-dns.sh - keep Pi-hole v6 local DNS records in step with the Ansible
# inventory, on both Pi-holes, through the Pi-hole REST API.
#
#   dns/pihole-dns.sh                 dry run: prints what would change
#   dns/pihole-dns.sh --apply         makes the changes
#   dns/pihole-dns.sh -i FILE [...]   use these inventories instead of the defaults
#
# Wanted records: every inventory host with an IPv4 `ansible_host` gets
#   "<ip> <name>.<domain> <name>"
# Per-host switches (host vars):  dns: false       no record for this host
#                                 dns_name: foo    record name, if not the host name
# Removals: names listed one per line in dns/remove.txt (# comments allowed).
#
# The script never changes a record that points somewhere else; it reports a
# CONFLICT and leaves it alone.
#
# Needs: curl, jq, ansible-inventory. Uses the Pi-hole ADMIN password: app
# passwords get 403 on PUT/DELETE (upstream bug), and "Permit destructive
# actions via API" must be on. Password comes from PIHOLE_PW_10_79_10_250 /
# PIHOLE_PW_10_79_10_249 if set, otherwise you're prompted (never echoed).
#
# Exit status: 0 clean, 1 if a Pi-hole could not be processed or a conflict
# was found.
set -euo pipefail

PIHOLES=(10.79.10.250 10.79.10.249)
DOMAIN=${DNS_DOMAIN:-greenbean.org}
SCHEME=${PIHOLE_SCHEME:-http}          # set PIHOLE_SCHEME=https if the Pi-holes serve it

# Default inventories, relative to the repo root. Missing files are skipped.
INVENTORIES=(
  ansible/node-exporter/inventory.yml
  lab-fleet/inventory.yml
  ansible/inventory/lab.yml
)
REMOVE_FILE=dns/remove.txt

usage() { sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; }

APPLY=no
custom_inv=()
while (($#)); do
  case "$1" in
    --apply)   APPLY=yes ;;
    -i)        [[ -n "${2:-}" ]] || { echo "-i needs a file"; exit 1; }
               custom_inv+=("$2"); shift ;;
    -h|--help) usage; exit 0 ;;
    *)         echo "unknown argument: $1"; usage; exit 1 ;;
  esac
  shift
done

for tool in curl jq ansible-inventory; do
  command -v "$tool" >/dev/null || { echo "$tool is missing"; exit 1; }
done

cd "$(dirname "$0")/.."                # repo root, so relative paths work from anywhere
((${#custom_inv[@]})) && INVENTORIES=("${custom_inv[@]}")

# ---- wanted records, from the inventory -------------------------------------
inv_args=()
for f in "${INVENTORIES[@]}"; do
  if [[ -e "$f" ]]; then inv_args+=(-i "$f"); else echo "note: inventory $f not found - skipped"; fi
done
((${#inv_args[@]})) || { echo "no inventory files found"; exit 1; }

inv_json=$(ansible-inventory "${inv_args[@]}" --list)

mapfile -t WANT < <(jq -r --arg d "$DOMAIN" '
  ._meta.hostvars | to_entries[]
  | select(.value.dns != false)
  | select((.value.ansible_host // "") | test("^[0-9]+(\\.[0-9]+){3}$"))
  | "\(.value.ansible_host) \((.value.dns_name // .key) | sub("\\.\($d)$"; ""))"
' <<<"$inv_json" | sort -V)

mapfile -t SKIPPED < <(jq -r '
  ._meta.hostvars | to_entries[]
  | select(.value.dns != false)
  | select(((.value.ansible_host // "") | test("^[0-9]+(\\.[0-9]+){3}$")) | not)
  | .key
' <<<"$inv_json")

REMOVE=()
[[ -f "$REMOVE_FILE" ]] && mapfile -t REMOVE < <(sed 's/#.*//; s/[[:space:]]//g' "$REMOVE_FILE" | grep -v '^$' || true)

echo "inventory: ${#WANT[@]} records wanted, ${#REMOVE[@]} names to remove"
((${#SKIPPED[@]})) && echo "note: no IPv4 ansible_host, no record: ${SKIPPED[*]}"

# A name must not be both wanted and removed.
for want in "${WANT[@]}"; do
  for name in "${REMOVE[@]}"; do
    [[ "${want#* }" == "$name" ]] && { echo "error: $name is in the inventory and in $REMOVE_FILE"; exit 1; }
  done
done

# ---- helpers ----------------------------------------------------------------
uri() { jq -rn --arg s "$1" '$s|@uri'; }

has_name() {  # has_name <line> <name>: true if the line lists name or name.DOMAIN
  local w
  for w in ${1#* }; do [[ "$w" == "$2" || "$w" == "$2.$DOMAIN" ]] && return 0; done
  return 1
}

SID='' SID_HOST=''
logout() {
  [[ -n "$SID" ]] && curl -sS --max-time 10 -X DELETE -H "X-FTL-SID: $SID" \
      "$SCHEME://$SID_HOST/api/auth" >/dev/null 2>&1
  SID='' SID_HOST=''
  return 0
}
trap logout EXIT                       # close the session even when something fails

api() {  # api <METHOD> <path>
  curl -fsS --max-time 15 -X "$1" -H "X-FTL-SID: $SID" "$SCHEME://$SID_HOST/api/$2"
}

conflicts=0

# Runs inside `if`, where `set -e` is off: every step that matters checks its own result.
process() {
  local ph=$1 var pw resp line name want ip state entry other
  local -a current=()

  var="PIHOLE_PW_${ph//./_}"
  pw="${!var:-}"
  [[ -n "$pw" ]] || { read -rsp "Admin password for $ph: " pw; echo; }

  # No -f here: a wrong password is an HTTP 401 with a JSON body, and we want to read it.
  resp=$(curl -sS --max-time 10 -X POST "$SCHEME://$ph/api/auth" \
           -H 'Content-Type: application/json' \
           -d "$(jq -n --arg p "$pw" '{password:$p}')") \
    || { echo "  cannot reach $ph"; return 1; }
  unset pw
  SID=$(jq -r '.session.sid // empty' <<<"$resp" 2>/dev/null) || SID=''
  [[ -n "$SID" ]] || { echo "  auth failed on $ph"; return 1; }
  SID_HOST=$ph

  resp=$(api GET config/dns/hosts) || { echo "  could not read records from $ph"; return 1; }
  mapfile -t current < <(jq -r '.config.dns.hosts[]' <<<"$resp")

  # 1. Removals
  for name in "${REMOVE[@]}"; do
    for line in "${current[@]}"; do
      has_name "$line" "$name" || continue
      echo "  DELETE    $line"
      if [[ $APPLY == yes ]]; then
        api DELETE "config/dns/hosts/$(uri "$line")" >/dev/null || { echo "  delete failed"; return 1; }
      fi
    done
  done

  # 2. Additions (skip names already present; flag a name that points elsewhere)
  for want in "${WANT[@]}"; do
    ip=${want% *}; name=${want#* }
    state=add; other=''
    for line in "${current[@]}"; do
      if has_name "$line" "$name"; then
        if [[ "${line%% *}" == "$ip" ]]; then state=ok; else state="conflict: $line"; fi
        break
      fi
      [[ "${line%% *}" == "$ip" ]] && other=$line
    done
    case "$state" in
      ok)        echo "  ok        $name.$DOMAIN -> $ip" ;;
      conflict*) echo "  CONFLICT  $name.$DOMAIN wants $ip, Pi-hole has [${state#conflict: }] - left alone"
                 conflicts=$((conflicts + 1)) ;;
      add)
        entry="$ip $name.$DOMAIN $name"
        [[ -n "$other" ]] && echo "  WARNING   $ip is already used by [$other]"
        echo "  ADD       $entry"
        if [[ $APPLY == yes ]]; then
          api PUT "config/dns/hosts/$(uri "$entry")" >/dev/null || { echo "  add failed"; return 1; }
        fi
        ;;
    esac
  done
  return 0
}

# ---- main loop ----------------------------------------------------------------
failed=0
for ph in "${PIHOLES[@]}"; do
  echo "=== $ph ($([[ $APPLY == yes ]] && echo APPLY || echo dry run))"
  if ! process "$ph"; then
    echo "  $ph NOT fully processed"
    failed=$((failed + 1))
  fi
  logout
done

((failed))    && echo "$failed Pi-hole(s) not fully processed - the two may now differ"
((conflicts)) && echo "$conflicts conflict(s) left alone"
(( failed == 0 && conflicts == 0 ))
