#!/usr/bin/env bash
# patch.sh - patch one server. Default is a dry run.
# Exit codes: 0 ok, 1 failed, 2 bad usage, 3 already running
set -euo pipefail

APPLY=false
LOCK=/run/lock/patch.lock
LOG=/var/log/patch.log

log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }
cleanup() { local rc=$?; log "finished, exit code $rc"; }

case "${1:-}" in
  "")      ;;
  --apply) APPLY=true ;;
  *)       echo "usage: $0 [--apply]" >&2; exit 2 ;;
esac

if [[ $EUID -ne 0 ]]; then echo "must run as root" >&2; exit 2; fi

exec 9>"$LOCK"
if ! flock -n 9; then echo "already running" >&2; exit 3; fi
trap cleanup EXIT

log "started, apply=$APPLY"
patch_apt() {
  export DEBIAN_FRONTEND=noninteractive
  apt-get -qq -o DPkg::Lock::Timeout=300 update
  if $APPLY; then
    apt-get -y -o DPkg::Lock::Timeout=300 -o Dpkg::Options::=--force-confold dist-upgrade 2>&1 | tee -a "$LOG"
  else
    apt-get -s dist-upgrade | grep '^Inst' | tee -a "$LOG" || log "nothing to update"
  fi
  if [[ -f /var/run/reboot-required ]]; then REBOOT=yes; else REBOOT=no; fi
}

patch_dnf() {
  if $APPLY; then
    dnf -y upgrade 2>&1 | tee -a "$LOG"
  else
    local rc=0
    dnf -q check-update 2>&1 | tee -a "$LOG" || rc=$?
    if [[ $rc -ne 0 && $rc -ne 100 ]]; then log "dnf failed, code $rc"; exit 1; fi
  fi
  if ! command -v needs-restarting >/dev/null; then REBOOT=unknown
  elif needs-restarting -r >/dev/null; then REBOOT=no
  else REBOOT=yes; fi
}

. /etc/os-release
case "$ID ${ID_LIKE:-}" in
  *debian*)        patch_apt ;;
  *rhel*|*fedora*) patch_dnf ;;
  *)               log "unsupported OS: $ID"; exit 1 ;;
esac

log "reboot needed: $REBOOT"
