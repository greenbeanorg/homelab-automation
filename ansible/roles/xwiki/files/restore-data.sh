#!/usr/bin/env bash
# Replace the data directory with the one in the archive, then compare the two.
# Prints the number of files. Run as root on the test VM, before Tomcat starts.
#   restore-data.sh <archive> [root directory, for testing]
set -euo pipefail
export LC_ALL=C
archive=$(realpath "$1")
cd "${2:-/}"
data=var/lib/xwiki/data
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# The whole list first, so a damaged archive stops us before anything is removed.
tar --quoting-style=literal -tf "$archive" >"$work/list"
grep "^$data/" "$work/list" | grep -v '/$' | sort >"$work/archive"
[ -s "$work/archive" ] || { echo "The archive holds no data files" >&2; exit 1; }

rm -rf "$data"
tar -xpf "$archive" "$data"

# Contents, sizes, owners and modes
tar -df "$archive" "$data" >&2
# Nothing missing, nothing extra
find "$data" ! -type d | sort >"$work/disk"
if ! diff "$work/archive" "$work/disk" >&2; then
  echo "File lists differ (< archive, > disk)" >&2
  exit 1
fi
wc -l <"$work/disk"
