#!/usr/bin/env python3
"""compare.py - check the new DNS servers against the answers recorded before the move.

  dns/compare.py BASELINE [--expect FILE] [--server IP ...] [--public]

BASELINE is a Phase 0 answers file: one line per lookup,
  "<name> A <ip>,<ip>"   or   "<ip> PTR <name>,<name>"
as written on 2026-12-20 (merrick:~/dns-baseline-2026-12-20/answers-249.txt).

Each lookup is repeated against every --server (default ns1 and ns2). Short names
are asked as <name>.greenbean.org, because the new servers are authoritative only for
the zone; a client's search domain supplies the suffix. CNAMEs are followed and only
the final addresses compared. Short PTR answers ("garrett.") are read as
"garrett.greenbean.org.".

--expect FILE lists approved differences, one per line:
  A   kea1.greenbean.org    -                        (should no longer exist)
  PTR 10.79.10.249          pihole2.greenbean.org.
A difference that matches is EXPECTED; anything else is a MISMATCH.

--public also compares the names in dns/public-names.txt with what the public
resolver returns (A, MX, TXT).

Exit status: 0 when every difference is expected, 1 otherwise.
"""
import argparse
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOMAIN = os.environ.get("DNS_DOMAIN", "greenbean.org")
SERVERS = ["10.79.10.53", "10.79.10.54"]
RESOLVER = os.environ.get("PUBLIC_RESOLVER", "9.9.9.9")
IPV4 = re.compile(r"^\d+\.\d+\.\d+\.\d+$")


def dig(server, *args):
    host, _, port = server.partition("#")
    out = subprocess.run(["dig", "+short", "+time=2", "+tries=2", f"@{host}", "-p", port or "53", *args],
                         capture_output=True, text=True)
    if out.returncode:
        return None
    return [l.strip() for l in out.stdout.splitlines() if l.strip() and not l.startswith(";")]


def fqdn(name):
    if name.endswith("."):
        name = name[:-1]
    return name if "." in name else f"{name}.{DOMAIN}"


def norm_ptr(value):
    value = value.rstrip(".")
    if "." not in value:
        value = f"{value}.{DOMAIN}"
    return value + "."


def new_answer(server, rtype, key):
    if rtype == "A":
        res = dig(server, fqdn(key), "A")
        return None if res is None else sorted(v for v in res if IPV4.match(v))
    res = dig(server, "-x", key)
    return None if res is None else sorted(norm_ptr(v) for v in res)


def old_answer(rtype, values):
    vals = [v for v in values.split(",") if v]
    return sorted(vals) if rtype == "A" else sorted(norm_ptr(v) for v in vals)


def load_expect(path):
    exp = {}
    if not path:
        return exp
    with open(path) as f:
        for line in f:
            line = line.split("#")[0].strip()
            if not line:
                continue
            rtype, key, *vals = line.split()
            key = fqdn(key) if rtype == "A" else key
            exp[(rtype, key)] = [] if vals == ["-"] else sorted(norm_ptr(v) if rtype == "PTR" else v for v in vals)
    return exp


def show(v):
    return ",".join(v) if v else "(none)"


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("baseline")
    p.add_argument("--expect", help="approved differences")
    p.add_argument("--server", action="append", help="server to test (repeatable; default ns1 and ns2)")
    p.add_argument("--public", action="store_true", help="also compare the public names with the public resolver")
    a = p.parse_args()
    servers = a.server or SERVERS
    expect = load_expect(a.expect)
    counts = {"same": 0, "EXPECTED": 0, "MISMATCH": 0, "SPLIT": 0, "ERROR": 0}
    seen = set()

    with open(a.baseline) as f:
        lines = [l.split(None, 2) for l in f if l.strip()]
    for parts in lines:
        key, rtype = parts[0], parts[1]
        values = parts[2].strip() if len(parts) > 2 else ""
        ident = (rtype, fqdn(key) if rtype == "A" else key)
        if ident in seen:                 # "kk1" and "kk1.greenbean.org" are one check
            continue
        seen.add(ident)
        old = old_answer(rtype, values)
        news = {s: new_answer(s, rtype, key) for s in servers}
        if any(v is None for v in news.values()):
            counts["ERROR"] += 1
            print(f"ERROR     {rtype} {ident[1]}  (a server did not answer)")
            continue
        first = news[servers[0]]
        if any(v != first for v in news.values()):
            counts["SPLIT"] += 1
            print(f"SPLIT     {rtype} {ident[1]}  " + "  ".join(f"{s}={show(v)}" for s, v in news.items()))
            continue
        if first == old:
            counts["same"] += 1
        elif ident in expect and expect[ident] == first:
            counts["EXPECTED"] += 1
            print(f"EXPECTED  {rtype} {ident[1]}  {show(old)} -> {show(first)}")
        else:
            counts["MISMATCH"] += 1
            want = f"  (expected {show(expect[ident])})" if ident in expect else ""
            print(f"MISMATCH  {rtype} {ident[1]}  was {show(old)}, now {show(first)}{want}")

    if a.public:
        with open(os.path.join(REPO, "dns/public-names.txt")) as f:
            names = [l.split("#")[0].strip() for l in f]
        for n in (n for n in names if n):
            name = DOMAIN if n == "@" else fqdn(n)
            for rtype in ("A", "MX", "TXT"):
                pub = dig(RESOLVER, name, rtype)
                new = dig(servers[0], name, rtype)
                if pub is None or new is None:
                    counts["ERROR"] += 1
                    print(f"ERROR     public {rtype} {name}")
                    continue
                # +short also prints CNAME targets ("host."); keep only real answers of this type
                keep = {"A": IPV4.match, "MX": re.compile(r"^\d+ ").match, "TXT": re.compile(r'^"').match}[rtype]
                pub, new = [v for v in pub if keep(v)], [v for v in new if keep(v)]
                if sorted(pub) == sorted(new):
                    counts["same"] += 1
                else:
                    counts["MISMATCH"] += 1
                    print(f"MISMATCH  public {rtype} {name}  public {show(sorted(pub))}, internal {show(sorted(new))}")

    print("summary: " + ", ".join(f"{v} {k}" for k, v in counts.items() if v))
    sys.exit(0 if counts["MISMATCH"] + counts["SPLIT"] + counts["ERROR"] == 0 else 1)


if __name__ == "__main__":
    main()
