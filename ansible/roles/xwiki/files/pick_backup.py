#!/usr/bin/env python3
"""Choose which night's backup to restore.

Reads "mtime size name" lines (stat -c '%Y %s %n') on stdin and prints JSON.
"""
import argparse
import json
import re
import sys
import time

NAME = re.compile(r"^cochran-(files|xwiki)-([a-z]{3})\.(tar|dump)$")
SAME_RUN_SECONDS = 3600


def read_listing(lines):
    nights = {}
    for line in lines:
        mtime, size, name = line.split()
        match = NAME.match(name)
        if match:
            kind = "files" if match[1] == "files" else "dump"
            night = nights.setdefault(match[2], {"day": match[2]})
            night.update({f"{kind}_name": name, f"{kind}_mtime": int(mtime), f"{kind}_size": int(size)})
    return nights


def complete(night):
    return (
        "files_mtime" in night
        and "dump_mtime" in night
        and abs(night["files_mtime"] - night["dump_mtime"]) <= SAME_RUN_SECONDS
    )


def pick(nights, day, max_age_hours, previous, now):
    """previous is the backup a database was already restored from, or None."""
    if previous and nights.get(previous["day"]) == previous and day in ("", previous["day"]):
        return previous
    if day:
        night = nights.get(day)
    else:
        archives = [n for n in nights.values() if "files_mtime" in n]
        night = max(archives, key=lambda n: n["files_mtime"], default=None)
    if night is None:
        raise ValueError("no files archive found for that choice")
    if not complete(night):
        raise ValueError(f"{night['day']}: the archive and the dump are not from the same run")
    age = (now - night["files_mtime"]) / 3600
    if age > max_age_hours:
        raise ValueError(f"{night['day']}: {age:.0f} hours old, the limit is {max_age_hours}")
    return night


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--day", default="")
    parser.add_argument("--max-age-hours", type=float, default=48)
    parser.add_argument("--previous", default="null")
    args = parser.parse_args()
    try:
        night = pick(read_listing(sys.stdin), args.day, args.max_age_hours, json.loads(args.previous), time.time())
    except ValueError as error:
        sys.exit(str(error))
    print(json.dumps(night))


if __name__ == "__main__":
    main()
