#!/usr/bin/env python3
"""
Custom Icinga2 check: queries the actual application table in appdb,
not just "can I connect to Postgres." Demonstrates the pattern of writing
a check against real application data rather than only infrastructure
liveness - the distinction that matters most for monitoring a real system.
"""
import argparse
import sys

import psycopg2


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", default="5432")
    parser.add_argument("--dbname", required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--password", required=True)
    args = parser.parse_args()

    try:
        conn = psycopg2.connect(
            host=args.host,
            port=args.port,
            dbname=args.dbname,
            user=args.user,
            password=args.password,
            connect_timeout=5,
        )
        cur = conn.cursor()
        cur.execute("SELECT count(*) FROM tasks;")
        count = cur.fetchone()[0]
        cur.close()
        conn.close()
    except Exception as e:
        # Nagios/Icinga2 exit code convention: 0=OK, 1=WARNING, 2=CRITICAL, 3=UNKNOWN
        print(f"CRITICAL - could not query appdb.tasks: {e}")
        sys.exit(2)

    # Perfdata format: label=value;warn;crit;min;max - thresholds left blank
    # here since an arbitrary task count has no meaningful warn/crit line for
    # this demo table, but the format is what Icinga2 graphs over time.
    print(f"OK - {count} tasks in database | tasks_count={count};;;;")
    sys.exit(0)


if __name__ == "__main__":
    main()
