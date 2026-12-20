#!/usr/bin/env python3
"""pdns-sync.py - keep records on the PowerDNS primary (ns1) in step with their sources.

  dns/pdns-sync.py inventory [--apply]     hosts from the Ansible inventories: A + PTR
  dns/pdns-sync.py public [--apply]        public-only names, copied from afraid.org
  dns/pdns-sync.py import FILE [--apply]   one-time import; the records then belong to the UI
  dns/pdns-sync.py ttl [--apply]           lower every record's TTL to the default, whoever owns
                                           it, and set each zone's SOA (also the negative TTL)

Dry run by default: prints what would change. --apply makes the changes, one API
call per zone, so each zone's serial goes up at most once per run.

Ownership. Every RRset (name + type) has at most one owner, shown in its comment:
  inventory    "managed-by: inventory"     this script, `inventory` mode
  public sync  "managed-by: public-sync"   this script, `public` mode
  UI           no marker                   PowerDNS-Admin, by hand
A mode only changes or deletes RRsets carrying its own marker. If it wants an RRset
that exists with other content and no marker (or another owner), it reports a
CONFLICT and leaves it alone. If the content already matches, it adopts the RRset
(adds its marker). `import` only creates what is missing and never adds a marker.

Inventory mode: every host with an IPv4 ansible_host gets "<name>.<domain> A <ip>" and
a PTR in whichever reverse zone exists on ns1. Host vars: `dns: false` skips the host,
`dns_name: foo` renames it, `dns_ptr: false` skips the PTR.

Public mode: names listed in dns/public-names.txt ("@" is the zone apex) are read
from the public nameservers. A name that has any internal record is skipped
("internal wins"). A CNAME pointing outside the zone is replaced by the target's
addresses, because Pi-hole does not follow a CNAME it gets from a forwarded zone.
If any public lookup fails, nothing is changed.

API key: $PDNS_API_KEY, else pdns_primary_api_key in ansible/group_vars/all/secrets.yml.
Exit status: 0 clean, 1 on a CONFLICT or error.
"""
import argparse
import ipaddress
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOMAIN = os.environ.get("DNS_DOMAIN", "greenbean.org")
API = os.environ.get("PDNS_API", "http://10.79.10.53:8081/api/v1/servers/localhost")
PUBLIC_NS = os.environ.get("PUBLIC_NS", "ns1.afraid.org")   # authoritative for the public zone
RESOLVER = os.environ.get("PUBLIC_RESOLVER", "9.9.9.9")    # to flatten CNAMEs to outside names
TTL = int(os.environ.get("DNS_TTL", "300"))   # records, and how long "no such name" is cached
SOA_TIMERS = "10800 3600 604800"               # refresh, retry, expire: ns2 serves 7 days without ns1
PUBLIC_TYPES = ["A", "AAAA", "CNAME", "MX", "TXT"]          # never NS or SOA

INVENTORIES = [
    "ansible/node-exporter/inventory.yml",
    "lab-fleet/inventory.yml",
    "ansible/inventory/lab.yml",
    "ansible/inventory/dns.yml",
    "dns/extra-hosts.yml",
]
MARK = {"inventory": "managed-by: inventory", "public": "managed-by: public-sync"}


def die(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def fqdn(name):
    """'host' -> 'host.greenbean.org.', '@' -> 'greenbean.org.', FQDNs keep their dot."""
    if name in ("@", ""):
        return f"{DOMAIN}."
    if name.endswith("."):
        return name
    if name == DOMAIN or name.endswith("." + DOMAIN):
        return name + "."
    return f"{name}.{DOMAIN}."


# ---- API ---------------------------------------------------------------------
def api_key():
    key = os.environ.get("PDNS_API_KEY")
    if key:
        return key
    path = os.path.join(REPO, "ansible/group_vars/all/secrets.yml")
    try:
        with open(path) as f:
            m = re.search(r'^pdns_primary_api_key:\s*"?([0-9a-f]{64})"?\s*$', f.read(), re.M)
    except OSError:
        m = None
    if not m:
        die("no API key: set PDNS_API_KEY or pdns_primary_api_key in secrets.yml")
    return m.group(1)


def api(method, path, body=None):
    req = urllib.request.Request(
        API + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"X-API-Key": KEY, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        die(f"API {method} {path}: HTTP {e.code} {e.read().decode(errors='replace')[:300]}")
    except urllib.error.URLError as e:
        die(f"API {method} {path}: {e.reason}")


class Server:
    """The zones on ns1 and their current RRsets."""

    def __init__(self):
        self.zones = {}  # zone name -> {(name, type): rrset}
        for z in api("GET", "/zones"):
            full = api("GET", f"/zones/{z['name']}")
            self.zones[z["name"]] = {(r["name"], r["type"]): r for r in full["rrsets"]}

    def zone_for(self, name):
        best = None
        for z in self.zones:
            if (name == z or name.endswith("." + z)) and (best is None or len(z) > len(best)):
                best = z
        return best

    def get(self, name, rtype):
        z = self.zone_for(name)
        return self.zones[z].get((name, rtype)) if z else None

    def at_name(self, name):
        z = self.zone_for(name)
        return [r for (n, _), r in self.zones.get(z, {}).items() if n == name] if z else []


def owner(rrset):
    for c in rrset.get("comments", []):
        for mode, mark in MARK.items():
            if c.get("content") == mark:
                return mode
    return None


def contents(rrset):
    return sorted(r["content"] for r in rrset["records"] if not r.get("disabled"))


def ptr_name(ip):
    return ipaddress.ip_address(ip).reverse_pointer + "."


# ---- planning ------------------------------------------------------------------
class Plan:
    def __init__(self, server, mode):
        self.server, self.mode = server, mode
        self.changes = {}  # zone -> list of rrset changes
        self.conflicts = 0
        self.counts = {}

    def _note(self, word, text):
        self.counts[word] = self.counts.get(word, 0) + 1
        if word != "ok" or VERBOSE:
            print(f"  {word:<9} {text}")

    def _push(self, zone, change):
        self.changes.setdefault(zone, []).append(change)

    def want(self, name, rtype, values, ttl=TTL, marker=True, only_create=False):
        """Make (name, rtype) hold exactly these values."""
        values = sorted(values)
        zone = self.server.zone_for(name)
        label = f"{name} {rtype} {' '.join(values)}"
        if zone is None:
            self._note("SKIP", f"{label}  (no zone for it on ns1)")
            return
        cur = self.server.get(name, rtype)
        mine = MARK[self.mode] if marker else None
        rrset = {"name": name, "type": rtype, "ttl": ttl, "changetype": "REPLACE",
                 "records": [{"content": v, "disabled": False} for v in values]}
        if mine:
            rrset["comments"] = [{"content": mine, "account": "pdns-sync"}]

        if rtype == "CNAME" or cur is None:
            others = [r for r in self.server.at_name(name) if (r["type"] == "CNAME") != (rtype == "CNAME")]
            if others:
                self.conflicts += 1
                types = ",".join(sorted(r["type"] for r in others))
                self._note("CONFLICT", f"{label}  (name already has {types}; a CNAME can't share a name)")
                return
        if cur is None:
            self._note("ADD", label)
            self._push(zone, rrset)
            return
        same = contents(cur) == values
        who = owner(cur)
        if only_create:
            if same:
                self._note("ok", label)
            else:
                self.conflicts += 1
                self._note("CONFLICT", f"{label}  (ns1 has {' '.join(contents(cur))})")
            return
        if who == self.mode:
            if same and cur["ttl"] == ttl:
                self._note("ok", label)
            else:
                self._note("UPDATE", f"{label}  (was {' '.join(contents(cur))})")
                self._push(zone, rrset)
        elif who is None and same:
            self._note("ADOPT", f"{label}  (same content, marker added)")
            self._push(zone, rrset)
        else:
            self.conflicts += 1
            by = who or "the UI"
            self._note("CONFLICT", f"{label}  (ns1 has {' '.join(contents(cur))}, owned by {by}) - left alone")

    def prune(self, wanted):
        """Delete RRsets carrying this mode's marker that are no longer wanted."""
        for zone, rrsets in self.server.zones.items():
            for key, r in rrsets.items():
                if owner(r) == self.mode and key not in wanted:
                    self._note("DELETE", f"{r['name']} {r['type']} {' '.join(contents(r))}")
                    self._push(zone, {"name": r["name"], "type": r["type"], "changetype": "DELETE"})

    def apply(self):
        for zone, rrsets in self.changes.items():
            api("PATCH", f"/zones/{zone}", {"rrsets": rrsets})
            print(f"  applied {len(rrsets)} change(s) to {zone}")


# ---- sources ---------------------------------------------------------------------
def inventory_hosts():
    args = []
    for rel in INVENTORIES:
        if os.path.exists(os.path.join(REPO, rel)):
            args += ["-i", rel]
        else:
            print(f"note: inventory {rel} not found - skipped")
    out = subprocess.run(["ansible-inventory", *args, "--list"], cwd=REPO,
                         capture_output=True, text=True)
    if out.returncode:
        die(f"ansible-inventory failed: {out.stderr.strip()[:300]}")
    hosts = {}
    for key, hv in json.loads(out.stdout).get("_meta", {}).get("hostvars", {}).items():
        ip = str(hv.get("ansible_host", ""))
        if hv.get("dns") is False or not re.fullmatch(r"\d+\.\d+\.\d+\.\d+", ip):
            continue
        name = fqdn(str(hv.get("dns_name", key)))
        if name in hosts and hosts[name][0] != ip:
            die(f"{name} has two addresses in the inventories: {hosts[name][0]} and {ip}")
        hosts[name] = (ip, hv.get("dns_ptr", True) is not False)
    return hosts


def run_inventory(plan):
    hosts = inventory_hosts()
    print(f"inventory: {len(hosts)} hosts")
    wanted, ptr_owner = set(), {}
    for name, (ip, want_ptr) in sorted(hosts.items(), key=lambda h: ipaddress.ip_address(h[1][0])):
        plan.want(name, "A", [ip])
        wanted.add((name, "A"))
        if want_ptr:
            rev = ptr_name(ip)
            if rev in ptr_owner:
                plan.conflicts += 1
                plan._note("CONFLICT", f"{rev} PTR wanted by {ptr_owner[rev]} and {name}; set dns_ptr: false on one")
                continue
            ptr_owner[rev] = name
            plan.want(rev, "PTR", [name])
            wanted.add((rev, "PTR"))
    plan.prune(wanted)


def dig(server, name, rtype):
    """Answer records for name/type, or None if the lookup itself failed."""
    host, _, port = server.partition("#")                      # "addr#port" for testing
    out = subprocess.run(["dig", "+time=3", "+tries=2", "+noall", "+comments", "+answer",
                          f"@{host}", "-p", port or "53", name, rtype], capture_output=True, text=True)
    status = re.search(r"status: (\w+)", out.stdout)
    if out.returncode or not status or status.group(1) not in ("NOERROR", "NXDOMAIN"):
        return None
    recs = []
    for line in out.stdout.splitlines():
        if line.startswith(";") or not line.strip():
            continue
        parts = line.split(None, 4)
        if len(parts) == 5 and parts[0].lower() == name.lower() and parts[3] == rtype:
            recs.append((int(parts[1]), parts[4].strip()))
    return recs


def run_public(plan, names_file):
    with open(names_file) as f:
        names = [l.split("#")[0].strip() for l in f]
    names = [fqdn(n) for n in names if n]
    print(f"public: {len(names)} names from {os.path.relpath(names_file, REPO)}, read from {PUBLIC_NS}")
    apex = f"{DOMAIN}."
    wanted = set()
    for name in names:
        internal = [r for r in plan.server.at_name(name)
                    if owner(r) != "public" and r["type"] not in ("SOA", "NS")]
        if name != apex and internal:
            plan._note("SKIP", f"{name}  (internal record wins: {','.join(sorted(r['type'] for r in internal))})")
            continue
        answers = {}
        for rtype in PUBLIC_TYPES:
            recs = dig(PUBLIC_NS, name, rtype)
            if recs is None:
                die(f"public lookup of {name} {rtype} at {PUBLIC_NS} failed - nothing changed")
            if recs:
                answers[rtype] = recs
        if "CNAME" in answers:
            ttl, target = answers.pop("CNAME")[0]
            if not (target == apex or target.endswith("." + apex)):
                for rtype in ("A", "AAAA"):          # flatten: Pi-hole won't chase it
                    recs = dig(RESOLVER, target, rtype)
                    if recs is None:
                        die(f"lookup of {target} {rtype} at {RESOLVER} failed - nothing changed")
                    if recs:
                        answers[rtype] = [(ttl, v) for _, v in recs]
            else:
                answers = {"CNAME": [(ttl, target)]}
        if not answers:
            plan._note("GONE", f"{name}  (no public records; listed in {os.path.basename(names_file)})")
            continue
        for rtype, recs in answers.items():
            if name == apex and any(r["type"] == rtype and owner(r) != "public" for r in internal):
                plan._note("SKIP", f"{name} {rtype}  (internal record wins)")
                continue
            plan.want(name, rtype, sorted({v for _, v in recs}), ttl=min(TTL, *(t for t, _ in recs)))
            wanted.add((name, rtype))
    plan.prune(wanted)


def run_import(plan, path):
    import yaml
    with open(path) as f:
        data = yaml.safe_load(f)
    recs = data.get("records", [])
    print(f"import: {len(recs)} records from {os.path.relpath(path, REPO)} (create-only, no marker)")
    for r in recs:
        name, rtype, value = fqdn(r["name"]), r["type"].upper(), str(r["content"])
        if rtype in ("CNAME", "PTR", "NS", "MX") and not value.endswith("."):
            value = fqdn(value) if rtype != "MX" else value
        if rtype == "TXT" and not value.startswith('"'):
            value = f'"{value}"'
        plan.want(name, rtype, [value], ttl=r.get("ttl", TTL), marker=False, only_create=True)
        if rtype == "A" and r.get("ptr", True):
            plan.want(ptr_name(value), "PTR", [name], marker=False, only_create=True)


def run_ttl(plan):
    """Lower TTLs above the default on every RRset except NS, keeping records and comments,
    and give each zone's SOA a real primary name and the default as its negative TTL."""
    print(f"ttl: every RRset to at most {TTL} s; SOA timers {SOA_TIMERS} {TTL}")
    for zone, rrsets in sorted(plan.server.zones.items()):
        for (name, rtype), r in sorted(rrsets.items()):
            if rtype == "NS":
                continue
            if rtype == "SOA":
                serial = r["records"][0]["content"].split()[2]
                want = f"ns1.{DOMAIN}. hostmaster.{DOMAIN}. {serial} {SOA_TIMERS} {TTL}"
                have = r["records"][0]["content"].split()
                if have[:2] + have[3:] == want.split()[:2] + want.split()[3:] and r["ttl"] == TTL:
                    plan._note("ok", f"{zone} SOA")
                    continue
                plan._note("UPDATE", f"{zone} SOA  {' '.join(have[:2] + have[3:])} -> {' '.join(want.split()[:2] + want.split()[3:])}")
                plan._push(zone, {"name": name, "type": "SOA", "ttl": TTL, "changetype": "REPLACE",
                                  "records": [{"content": want, "disabled": False}]})
            elif r["ttl"] > TTL:
                plan._note("UPDATE", f"{name} {rtype}  ttl {r['ttl']} -> {TTL}")
                change = {"name": name, "type": rtype, "ttl": TTL, "changetype": "REPLACE",
                          "records": [{"content": x["content"], "disabled": x.get("disabled", False)}
                                      for x in r["records"]]}
                if r.get("comments"):
                    change["comments"] = [{"content": c["content"], "account": c.get("account", "")}
                                          for c in r["comments"]]
                plan._push(zone, change)
            else:
                plan._note("ok", f"{name} {rtype}")


def main():
    global KEY, VERBOSE
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("mode", choices=["inventory", "public", "import", "ttl"])
    p.add_argument("file", nargs="?", help="records file (import) or names file (public)")
    p.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    p.add_argument("-v", "--verbose", action="store_true", help="also list records that are already right")
    a = p.parse_args()
    VERBOSE = a.verbose
    if a.mode == "import" and not a.file:
        p.error("import needs a records file")
    KEY = api_key()
    plan = Plan(Server(), a.mode)
    print(f"=== {a.mode} ({'APPLY' if a.apply else 'dry run'}) against {API}")
    if a.mode == "inventory":
        run_inventory(plan)
    elif a.mode == "public":
        run_public(plan, a.file or os.path.join(REPO, "dns/public-names.txt"))
    elif a.mode == "ttl":
        run_ttl(plan)
    else:
        run_import(plan, a.file)
    summary = ", ".join(f"{v} {k}" for k, v in sorted(plan.counts.items())) or "nothing to do"
    print(f"summary: {summary}")
    if a.apply and plan.changes:
        plan.apply()
    elif plan.changes:
        print("dry run: nothing changed. Add --apply to make these changes.")
    sys.exit(1 if plan.conflicts else 0)


KEY = None
VERBOSE = False
if __name__ == "__main__":
    main()
