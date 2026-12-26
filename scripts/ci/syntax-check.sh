#!/usr/bin/env bash
# Syntax-check every playbook: each .yml outside roles/ that is a list of
# plays with a "hosts:" line.
# Needs no inventory, vault or network.
set -uo pipefail
cd "$(dirname "$0")/../.." || exit 1

fail=0 count=0
while IFS= read -r playbook; do
  count=$((count + 1))
  if out=$(cd "$(dirname "$playbook")" &&
    ansible-playbook --syntax-check -i localhost, "$(basename "$playbook")" 2>&1); then
    echo "ok    $playbook"
  else
    echo "FAIL  $playbook"
    printf '%s\n' "$out"
    fail=1
  fi
done < <(git ls-files --cached --others --exclude-standard 'ansible/*.yml' 'lab-fleet/*.yml' | grep -v '/roles/' |
  xargs grep -lE '^- ' | xargs grep -lE '^(- |  )hosts:')

[ "$count" -gt 0 ] || { echo "no playbooks found"; exit 1; }
echo "$count playbooks checked"
exit "$fail"
