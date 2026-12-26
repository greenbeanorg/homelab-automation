#!/usr/bin/env bash
# Run CI's checks on the working tree, including files not yet committed.
# Reaches no hosts and needs no secrets. A missing tool is reported as SKIP.
#
#   python3 -m venv .venv && .venv/bin/pip install -r .github/requirements.txt
#   scripts/check.sh
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
[ -d .venv/bin ] && PATH="$PWD/.venv/bin:$PATH"

tmp=$(mktemp -d) || exit 1
trap 'rm -rf "$tmp"' EXIT
fail=0 skipped=0

run() { # name, command...
  local name=$1
  shift
  if "$@" >"$tmp/out" 2>&1; then
    echo "ok    $name"
  else
    echo "FAIL  $name"
    tail -n 60 "$tmp/out"
    fail=1
  fi
}
skip() {
  echo "SKIP  $1: $2"
  skipped=$((skipped + 1))
}
have() { command -v "$1" >/dev/null 2>&1; }

# Tracked and new files that exist, one per line
files() {
  git ls-files --cached --others --exclude-standard -- "$@" | sort -u |
    while IFS= read -r f; do [ -f "$f" ] && printf '%s\n' "$f"; done
}

shell_scripts() {
  files '*.sh' scripts/pre-commit 'scripts/pre-commit.d/*' | tr '\n' '\0' |
    xargs -0 shellcheck --severity=warning
}

# The pre-commit hook scans what is staged, so stage everything in a throwaway
# index and object store. The real ones are left alone.
secret_scan() (
  objects=$(realpath "$(git rev-parse --git-path objects)")
  cp "$(git rev-parse --git-path index)" "$tmp/index" && mkdir "$tmp/objects" || exit 1
  export GIT_INDEX_FILE="$tmp/index" GIT_OBJECT_DIRECTORY="$tmp/objects"
  export GIT_ALTERNATE_OBJECT_DIRECTORIES="$objects"
  git add --all && scripts/pre-commit
)

# Provider downloads go to a cache, away from any real .terraform directory.
terraform_dir() {
  local dir=$1
  export TF_DATA_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/homelab-check/${dir//\//_}"
  mkdir -p "$TF_DATA_DIR" &&
    terraform -chdir="$dir" fmt -check -diff &&
    terraform -chdir="$dir" init -backend=false -input=false &&
    terraform -chdir="$dir" validate
}

if have ansible-playbook; then run "playbook syntax" scripts/ci/syntax-check.sh
else skip "playbook syntax" "no ansible-playbook"; fi

if have ansible-lint; then run "ansible-lint" ansible-lint ansible lab-fleet
else skip "ansible-lint" "not installed"; fi

if have shellcheck; then run "shellcheck" shell_scripts
else skip "shellcheck" "not installed"; fi

if have ruff; then run "python errors" ruff check --isolated --select E9,F .
else skip "python errors" "no ruff"; fi

run "secret scan" secret_scan
run "monitoring targets" python3 monitoring/gen-targets.py --check

while IFS= read -r dir; do
  if have terraform; then run "terraform in $dir" terraform_dir "$dir"
  else skip "terraform in $dir" "not installed"; fi
done < <(files '*.tf' | xargs -r -n 1 dirname | sort -u)

if have promtool; then run "prometheus rules" promtool check rules monitoring/prometheus/rules/*.yml
else skip "prometheus rules" "no promtool"; fi
skip "alert unit tests" "CI only"

echo
if [ "$fail" -ne 0 ]; then
  echo "FAILED"
else
  echo "Passed, $skipped skipped"
fi
exit "$fail"
