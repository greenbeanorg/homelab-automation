#!/usr/bin/env bash
# merrick-home-backup.sh - nightly backup of what merrick holds that exists nowhere else.
#
# An allow-list, not a mirror of the home folder. Each run builds STAGE from scratch:
#
#   home/    ~/.ssh (config, known_hosts, authorized_keys, *.pub - never private keys),
#            ~/.config, top-level dotfiles, ~/REPORT.md
#   repos/   for every git repo (and worktree) under REPO_ROOTS, only what GitHub lacks:
#              unpushed.bundle     commits on local branches that no remote has
#                                  (the whole history if the repo has no remote)
#              uncommitted.patch   `git diff --binary HEAD`: staged + unstaged edits
#              files/              untracked and gitignored files (secrets.yml, .env,
#                                  tfstate...) minus rebuildable junk (JUNK_RE) and
#                                  files over MAX_FILE_MB (binaries, builds; logged)
#   MANIFEST.tsv  repo path, remote URL, branch, HEAD commit - what to clone on restore
#
# STAGE is then mirrored (--delete) to the ssh alias truenas-homebackup, whose key is
# restricted on TrueNAS to `rrsync -wo .../important/backup/CURRENT-merrick`. If any step
# fails, nothing is pushed and TrueNAS keeps the last good copy. Restic carries it to kk1.
#
#   merrick-home-backup.sh            build, check size, push, ping healthchecks
#   merrick-home-backup.sh --dry-run  build and report only; no push, no pings
set -euo pipefail

REPO_ROOTS=("$HOME/git" "$HOME/src")
STAGE=$HOME/.local/state/merrick-home-backup/stage
DEST=truenas-homebackup:aba/
MAX_MB=${HOME_BACKUP_MAX_MB:-1024}   # guard for kk1's disk: fail instead of pushing more
MAX_FILE_MB=${HOME_BACKUP_MAX_FILE_MB:-5}   # untracked/ignored files above this are skipped
HC_URL_FILE=${HOME_BACKUP_HC_URL_FILE:-$HOME/.config/merrick-home-backup/healthchecks-url}
JUNK_RE='(^|/)(node_modules|target|\.venv|venv|dist|build|__pycache__|\.terraform|\.pytest_cache|\.mypy_cache|\.next|\.cache)(/|$)|\.pyc$'

DRY=0; [ "${1:-}" = "--dry-run" ] && DRY=1
log() { printf '%s %s\n' "$(date +%T)" "$*"; }
hc() {
  [ "$DRY" -eq 0 ] && [ -r "$HC_URL_FILE" ] || return 0
  curl -fsS -m 10 --retry 3 -o /dev/null "$(cat "$HC_URL_FILE")$1" || log "warning: healthchecks ping $1 failed"
}
on_exit() {
  local rc=$?
  if [ "$rc" -ne 0 ]; then log "FAILED (exit $rc)"; hc /fail; fi
}
trap on_exit EXIT

hc /start
rm -rf "$STAGE"; mkdir -p "$STAGE/home" "$STAGE/repos"

# --- home: allow-list ---------------------------------------------------------
rsync -a \
  --include='/.ssh/' --include='/.ssh/config' --include='/.ssh/known_hosts*' \
  --include='/.ssh/authorized_keys' --include='/.ssh/*.pub' --exclude='/.ssh/*' \
  --include='/.config/' --include='/.config/**' \
  --exclude='/.*/' --include='/.*' --include='/REPORT.md' --exclude='*' \
  "$HOME/" "$STAGE/home/"
log "home: $(du -sh "$STAGE/home" | cut -f1)"

# --- repos: only what GitHub lacks ---------------------------------------------
printf 'path\tremote\tbranch\thead\n' > "$STAGE/MANIFEST.tsv"
mapfile -t mains < <(for r in "${REPO_ROOTS[@]}"; do
  [ -d "$r" ] && find "$r" -mindepth 2 -maxdepth 2 -name .git -type d -printf '%h\n'; done | sort)

for main in "${mains[@]}"; do
  rel=${main#"$HOME"/}
  out=$STAGE/repos/$rel
  mkdir -p "$out"
  # unpushed commits: one bundle per repository (worktrees share its branches)
  # (HEAD too, so a detached checkout's commits are not missed)
  refs=(--branches); git -C "$main" rev-parse -q --verify HEAD >/dev/null && refs+=(HEAD)
  n=$(git -C "$main" rev-list --count "${refs[@]}" --not --remotes 2>/dev/null || echo 0)
  if [ "$n" -gt 0 ]; then
    git -C "$main" bundle create "$out/unpushed.bundle" "${refs[@]}" --not --remotes 2>/dev/null
    git -C "$main" bundle verify "$out/unpushed.bundle" >/dev/null 2>&1 \
      || { log "$rel: bundle does not verify"; exit 1; }
  fi
  # every worktree of this repo (the main one first)
  while IFS= read -r wt; do
    wrel=${wt#"$HOME"/}
    wout=$STAGE/repos/$wrel
    mkdir -p "$wout"
    remote=$(git -C "$wt" remote get-url origin 2>/dev/null || git -C "$wt" remote get-url "$(git -C "$wt" remote | head -1)" 2>/dev/null || echo NONE)
    branch=$(git -C "$wt" symbolic-ref --short -q HEAD || echo DETACHED)
    head=$(git -C "$wt" rev-parse -q --verify HEAD || echo NONE)
    printf '%s\t%s\t%s\t%s\n' "$wrel" "$remote" "$branch" "$head" >> "$STAGE/MANIFEST.tsv"
    if [ "$head" != NONE ] && ! git -C "$wt" diff --quiet HEAD; then
      git -C "$wt" diff --binary HEAD > "$wout/uncommitted.patch"
    fi
    git -C "$wt" ls-files -z --others --exclude-standard > "$wout/.untracked"
    git -C "$wt" ls-files -z --others --ignored --exclude-standard >> "$wout/.untracked"
    tr '\0' '\n' < "$wout/.untracked" | grep -vE "$JUNK_RE" | tr '\n' '\0' > "$wout/.keep" || true
    big=0
    if [ -s "$wout/.keep" ]; then
      rsync -a --from0 --files-from="$wout/.keep" --max-size="${MAX_FILE_MB}m" "$wt/" "$wout/files/"
      while IFS= read -r -d '' f; do
        if [ -f "$wt/$f" ] && [ "$(stat -c %s "$wt/$f")" -gt $((MAX_FILE_MB * 1024 * 1024)) ]; then
          big=$((big + 1)); [ "$big" -le 3 ] && log "$wrel: skipped (over ${MAX_FILE_MB} MB): $f"
        fi
      done < "$wout/.keep"
    fi
    rm -f "$wout/.untracked" "$wout/.keep"
    summary="${n} unpushed"; [ "$wt" != "$main" ] && summary="worktree"
    [ -f "$wout/uncommitted.patch" ] && summary+=", uncommitted edits"
    [ -d "$wout/files" ] && summary+=", $(find "$wout/files" -type f | wc -l) untracked/ignored file(s)"
    [ "$big" -gt 0 ] && summary+=", $big large file(s) skipped"
    if [ "$head" = NONE ]; then summary+=", no commits yet"
    elif [ "$remote" = NONE ]; then summary+=", NO REMOTE (full history bundled)"; fi
    log "$wrel: $summary"
  done < <(git -C "$main" worktree list --porcelain | sed -n 's/^worktree //p')
done
find "$STAGE/repos" -depth -type d -empty -delete

# --- size guard and push --------------------------------------------------------
mb=$(du -sm "$STAGE" | cut -f1)
log "stage: ${mb} MB in $(find "$STAGE" -type f | wc -l) files (limit ${MAX_MB} MB)"
[ "$mb" -le "$MAX_MB" ] || { log "stage over ${MAX_MB} MB - not pushing (see the lines above)"; exit 1; }

if [ "$DRY" -eq 1 ]; then log "dry run: nothing pushed. Stage left at $STAGE"; exit 0; fi
rsync -rltDH --delete "$STAGE/" "$DEST"
log "done"
hc ""
