#!/usr/bin/env python3
"""pbs-metrics.py - publish the age of each guest's newest PBS backup for node_exporter.

Usage: pbs-metrics.py EXPECTED.json DATASTORE_PATH TEXTFILE

EXPECTED.json lists the guests that must have backups. Prometheus compares each one's
newest backup with its own limit, so a job that failed and a job that never ran both
show up. A guest with no backup at all is reported as timestamp 0, which is always late.

Only finished backups count: PBS writes index.json.blob last, so a snapshot folder
without it is still running or was cut short. Read only.
"""
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


def newest(group):
    """(time of the newest finished snapshot, number of finished snapshots)"""
    times = []
    for snap in group.glob("20*T*Z"):
        manifest = snap / "index.json.blob"
        if manifest.is_file() and manifest.stat().st_size > 0:
            started = datetime.strptime(snap.name, "%Y-%m-%dT%H:%M:%SZ")
            times.append(int(started.replace(tzinfo=timezone.utc).timestamp()))
    return max(times, default=0), len(times)


def main():
    expected_file, datastore, out = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    if not (datastore / ".chunks").is_dir():
        sys.exit(f"{datastore} is not a mounted PBS datastore")
    expected = json.loads(Path(expected_file).read_text())
    if not expected:
        sys.exit("no expected guests listed")

    newest_lines, limit_lines, count_lines = [], [], []
    for g in expected:
        stamp, count = newest(datastore / "ns" / g["pve"] / g["type"] / str(g["vmid"]))
        labels = f'{{guest="{g["guest"]}",vmid="{g["vmid"]}",pve="{g["pve"]}"}}'
        newest_lines.append(f"pbs_backup_newest_timestamp_seconds{labels} {stamp}")
        limit_lines.append(f"pbs_backup_max_age_seconds{labels} {int(g['max_age_hours']) * 3600}")
        count_lines.append(f"pbs_backup_snapshots{labels} {count}")

    lines = [
        "# HELP pbs_backup_newest_timestamp_seconds Start of the newest finished backup (0 = none).",
        "# TYPE pbs_backup_newest_timestamp_seconds gauge", *newest_lines,
        "# HELP pbs_backup_max_age_seconds Oldest the newest backup may be before it is late.",
        "# TYPE pbs_backup_max_age_seconds gauge", *limit_lines,
        "# HELP pbs_backup_snapshots Finished backups held for the guest.",
        "# TYPE pbs_backup_snapshots gauge", *count_lines,
        "# HELP pbs_metrics_last_run_timestamp_seconds When this script last finished.",
        "# TYPE pbs_metrics_last_run_timestamp_seconds gauge",
        f"pbs_metrics_last_run_timestamp_seconds {int(time.time())}",
    ]
    tmp = out.with_name(f".{out.name}.tmp")
    tmp.write_text("\n".join(lines) + "\n")
    os.chmod(tmp, 0o644)
    tmp.replace(out)


if __name__ == "__main__":
    main()
