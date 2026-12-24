#!/usr/bin/env bash
# Allow each host's backup key on TrueNAS, restricted to adding files in its own folder.
# Safe to repeat: keys already present are left alone. Run from merrick.
#   truenas-authorize.sh odroid@10.79.10.40 aba@10.79.20.113
set -euo pipefail
NAS=aba@10.79.20.20
ROOT=/mnt/tank/storage/important/backup/GREENBEAN.ORG

for target in "$@"; do
  pub=$(ssh "$target" sudo cat /etc/host-backup/id_ed25519.pub)
  [[ $pub =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+\ host-backup@([a-z0-9-]+)$ ]] || { echo "$target: unexpected key: $pub" >&2; exit 1; }
  name=${BASH_REMATCH[1]}
  # shellcheck disable=SC2029  # expand here on purpose
  ssh "$NAS" "mkdir -p '$ROOT/$name' && python3 - '$name' '$pub' '$ROOT'" <<'PY'
import json, subprocess, sys
name, pub, root = sys.argv[1:]
u = json.loads(subprocess.check_output(["midclt", "call", "user.query",
        json.dumps([["username", "=", "aba"]]), json.dumps({"get": True})]))
keys = (u.get("sshpubkey") or "").strip()
if pub.split()[1] in keys:
    print(f"{name}: already present, nothing changed")
    raise SystemExit
if not keys:
    raise SystemExit("TrueNAS returned no existing keys for aba; stopping instead of overwriting")
new = f'command="/usr/bin/rrsync -wo -no-del {root}/{name}",restrict {pub}'
subprocess.check_call(["midclt", "call", "user.update", str(u["id"]),
        json.dumps({"sshpubkey": keys + "\n" + new})], stdout=subprocess.DEVNULL)
print(f"{name}: added; aba now has {len(keys.splitlines()) + 1} keys")
PY
done
