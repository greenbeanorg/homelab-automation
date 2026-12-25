#!/usr/bin/env bash
# host-backup.sh - nightly backup of one host's config (and optionally a PostgreSQL
# database), pushed to TrueNAS. Installed by ansible/host-backup.yml; runs as root.
#
# Settings come from /etc/host-backup/host-backup.conf:
#   PATHS=(...)    files and directories to archive; a missing one fails the run
#   PG_DB=name     optional: also pg_dump this database
#   PG_TABLE=name  required with PG_DB: a table whose data must be in the dump
#   PG_CONTAINER=  optional: the database runs in this Docker container
#   PG_USER=name   required with PG_CONTAINER: the database user to dump as
#   DEST=...       rsync destination
#
# Files are named by weekday, so TrueNAS always holds the last 7 and nothing needs
# deleting there. The SSH key is restricted to `rrsync -wo -no-del` on this host's own
# folder. Archives are deliberately NOT compressed: restic (important/ -> kk1) can then
# deduplicate them from night to night.
#
# healthchecks.io: pings <url>/start, <url>, or <url>/fail if healthchecks-url exists.
set -euo pipefail
umask 077

CONF_DIR=${HOST_BACKUP_CONF_DIR:-/etc/host-backup}
STAGE=${HOST_BACKUP_STAGE:-/var/backups/host-backup}
HC_URL_FILE=$CONF_DIR/healthchecks-url
PATHS=(); PG_DB=; PG_TABLE=; PG_CONTAINER=; PG_USER=; DEST=
# shellcheck source=/dev/null
. "$CONF_DIR/host-backup.conf"

host=$(uname -n); host=${host%%.*}
day=$(TZ=America/New_York date +%a | tr '[:upper:]' '[:lower:]')

log() { printf '%s %s\n' "$(date +%T)" "$*"; }
hc() {
  [ -r "$HC_URL_FILE" ] || return 0
  curl -fsS -m 10 --retry 3 -o /dev/null "$(cat "$HC_URL_FILE")$1" || log "warning: healthchecks ping $1 failed"
}
on_exit() {
  local rc=$?
  rm -f "$STAGE"/*.part
  if [ "$rc" -ne 0 ]; then log "FAILED (exit $rc)"; hc /fail; fi
}
trap on_exit EXIT

hc /start
mkdir -p "$STAGE"
if [ "${#PATHS[@]}" -eq 0 ] || [ -z "$DEST" ]; then log "PATHS and DEST must be set"; exit 1; fi

if [ -n "$PG_DB" ]; then
  : "${PG_TABLE:?must be set with PG_DB}"
  out=$STAGE/$host-$PG_DB-$day.dump
  if [ -n "$PG_CONTAINER" ]; then
    : "${PG_USER:?must be set with PG_CONTAINER}"
    docker exec "$PG_CONTAINER" pg_dump -Fc -Z0 -U "$PG_USER" "$PG_DB" > "$out.part"
    toc=$(docker exec -i "$PG_CONTAINER" pg_restore -l < "$out.part")
  else
    (cd / && runuser -u postgres -- pg_dump -Fc -Z0 "$PG_DB") > "$out.part"
    toc=$(pg_restore -l "$out.part")
  fi
  grep -q "TABLE DATA [^ ]* $PG_TABLE " <<<"$toc" || { log "dump has no data for table $PG_TABLE"; exit 1; }
  mv "$out.part" "$out"
  log "database $PG_DB: $(du -h "$out" | cut -f1), $(grep -c 'TABLE DATA' <<<"$toc") tables"
fi

out=$STAGE/$host-files-$day.tar
rc=0
tar --warning=no-file-changed -C / -cf "$out.part" "${PATHS[@]#/}" || rc=$?
# tar exits 1 when a live file changed while being read, 2 on a real error
[ "$rc" -le 1 ] || { log "tar failed (exit $rc)"; exit 1; }
n=$(tar -tf "$out.part" | grep -vc '/$' || true)
[ "$n" -gt 0 ] || { log "archive holds no files"; exit 1; }
mv "$out.part" "$out"
log "files: $(du -h "$out" | cut -f1), $n files"

export RSYNC_RSH="ssh -i $CONF_DIR/id_ed25519 -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes -o UserKnownHostsFile=$CONF_DIR/known_hosts"
rsync -rltDH "$STAGE/" "$DEST"
log "pushed to $DEST"
hc ""
