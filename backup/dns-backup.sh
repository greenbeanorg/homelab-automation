#!/usr/bin/env bash
# dns-backup.sh - consistent copies of the DNS databases, pushed to TrueNAS.
#
#   ns1 (PowerDNS, SQLite in WAL mode)   sqlite3 ".backup" on ns1
#   PowerDNS-Admin (SQLite in a volume)  Python's sqlite3 backup API inside the container
#
# A plain copy of a live SQLite file can be torn or miss WAL contents; the backup API
# gives a consistent snapshot. Each copy is checked here (integrity_check + a row count)
# before it is kept.
#
# Copies are dated, kept STAGE/<source>/ on merrick for KEEP_DAYS, and pushed with
# rsync to the ssh alias truenas-dnsbackup. That key is restricted on TrueNAS to
# `rrsync -wo -no-del /mnt/tank/storage/important/backup/dns`: it can add files there
# and nothing else (no shell, no reads, no deletes). Restic carries important/ to kk1.
#
# healthchecks.io: pings <url>/start, <url> on success, <url>/fail on failure, if the
# URL file exists (kept out of git).
set -euo pipefail

NS1=root@10.79.10.53
UI=aba@10.79.20.111
DEST=truenas-dnsbackup
STAGE=${DNS_BACKUP_STAGE:-$HOME/dns-backup}
KEEP_DAYS=${DNS_BACKUP_KEEP_DAYS:-14}
HC_URL_FILE=${DNS_BACKUP_HC_URL_FILE:-$HOME/.config/dns-backup/healthchecks-url}
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=10)

stamp=$(date +%Y%m%d-%H%M)
log() { printf '%s %s\n' "$(date +%T)" "$*"; }

hc() {
  [ -r "$HC_URL_FILE" ] || return 0
  curl -fsS -m 10 --retry 3 -o /dev/null "$(cat "$HC_URL_FILE")$1" || log "warning: healthchecks ping $1 failed"
}

on_exit() {
  local rc=$?
  rm -f "$STAGE"/*/*.part "$STAGE"/*/*.part-*
  if [ "$rc" -ne 0 ]; then log "FAILED (exit $rc)"; hc /fail; fi
}
trap on_exit EXIT

# verify FILE TABLE: SQLite integrity check passes and TABLE has at least one row
verify() {
  python3 - "$1" "$2" <<'PY'
import sqlite3, sys
path, table = sys.argv[1], sys.argv[2]
try:
    db = sqlite3.connect(f"file:{path}?immutable=1", uri=True)  # read only the file: no -wal/-shm created
    check = db.execute("PRAGMA integrity_check").fetchone()[0]
    rows = db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
except sqlite3.Error as e:
    print(f"not a usable SQLite database: {e}", file=sys.stderr)
    sys.exit(1)
good = check == "ok" and rows > 0
print(f"integrity {check}, {rows} rows in {table}", file=sys.stdout if good else sys.stderr)
sys.exit(0 if good else 1)
PY
}

hc /start
mkdir -p "$STAGE/ns1" "$STAGE/pdns-admin"

log "ns1: sqlite3 .backup"
out=$STAGE/ns1/pdns-$stamp.sqlite3
# shellcheck disable=SC2016  # $t must expand on ns1, not here
"${SSH[@]}" "$NS1" 'set -e; t=$(mktemp); trap "rm -f $t" EXIT
  sqlite3 /var/lib/powerdns/pdns.sqlite3 ".backup $t"; cat "$t"' > "$out.part"
msg=$(verify "$out.part" records)   # assignment, so set -e stops on a failed check
log "ns1: $msg"
mv "$out.part" "$out"

log "pdns-admin: sqlite3 backup API in the container"
out=$STAGE/pdns-admin/powerdns-admin-$stamp.db
"${SSH[@]}" "$UI" 'sudo docker exec -i powerdns-admin python3 -' > "$out.part" <<'PY'
import os, sqlite3, sys, tempfile
src = sqlite3.connect("file:/data/powerdns-admin.db?mode=ro", uri=True)
fd, tmp = tempfile.mkstemp()
os.close(fd)
dst = sqlite3.connect(tmp)
src.backup(dst)
dst.close()
src.close()
with open(tmp, "rb") as f:
    sys.stdout.buffer.write(f.read())
os.unlink(tmp)
PY
msg=$(verify "$out.part" user)
log "pdns-admin: $msg"
mv "$out.part" "$out"

log "push to $DEST"
rsync -rltDH "$STAGE/" "$DEST:"

find "$STAGE" -type f \( -name '*.sqlite3' -o -name '*.db' \) -mtime +"$KEEP_DAYS" -print -delete \
  | sed 's/^/pruned locally: /'

log "done"
hc ""
