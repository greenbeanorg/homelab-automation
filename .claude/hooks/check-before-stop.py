#!/usr/bin/env python3
"""Stop hook: Claude can't finish while scripts/check.sh fails.

Quiet when nothing changed since the last pass, so questions stay fast. If the
check fails twice on identical files, Claude is stuck and may stop to say so.

The answer is JSON rather than exit code 2, because Claude Code lets an exit 2
through when the error text contains "No such file".
"""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[2]
os.chdir(root)


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, check=True).stdout


def fingerprint():
    digest = hashlib.sha256(git("rev-parse", "HEAD") + git("diff", "HEAD", "--binary"))
    for name in git("ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
        path = Path(os.fsdecode(name))
        if name and path.is_file():
            digest.update(name + path.read_bytes())
    return digest.hexdigest()


sys.stdin.read()
state = Path(os.fsdecode(git("rev-parse", "--git-path", "claude-check").strip()))
now = fingerprint()
last = state.read_text().split() if state.exists() else []

if last == ["pass", now]:
    sys.exit(0)

clean = not git("status", "--porcelain").strip()
on_master = git("rev-parse", "HEAD") == git("rev-parse", "origin/master")
if clean and on_master:
    sys.exit(0)

result = subprocess.run(["scripts/check.sh"], capture_output=True, text=True)
if result.returncode == 0:
    state.write_text(f"pass {now}")
    sys.exit(0)

if last == ["fail", now]:
    print(json.dumps({"systemMessage": "scripts/check.sh is still failing."}))
    sys.exit(0)

state.write_text(f"fail {now}")
output = (result.stdout + result.stderr)[-6000:]
print(json.dumps({
    "decision": "block",
    "reason": "scripts/check.sh failed. Fix the cause, without weakening the "
              "check. If you can't, tell Andy what fails and why.\n\n" + output,
}))
