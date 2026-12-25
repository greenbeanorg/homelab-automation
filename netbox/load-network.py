#!/usr/bin/env python3
"""Load netbox/network.yml into NetBox: site, VLANs, prefixes, DHCP ranges, gateways.

  load-network.py            show what would change; writes nothing
  load-network.py --apply    create and update, then read everything back

Never deletes. VLANs, prefixes and ranges that are in NetBox but not in the file are
listed at the end. The API token comes from ~/.netbox-token.
"""
import json
import os
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request

import yaml

URL = os.environ.get("NETBOX_URL", "http://10.79.20.111:8000") + "/api/"
AUTH = "Bearer " + pathlib.Path("~/.netbox-token").expanduser().read_text().strip()


def call(method, path, body=None):
    headers = {"Authorization": AUTH, "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(URL + path, None if body is None else json.dumps(body).encode(),
                                 headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path}: HTTP {e.code} {e.read()[:500].decode(errors='replace')}")
    except urllib.error.URLError as e:
        sys.exit(f"cannot reach {URL}: {e.reason}")


def flat(value):
    """NetBox returns choices as {value, label} and related objects as {id, ...}."""
    if isinstance(value, dict):
        return value.get("value", value.get("id"))
    return value


class Loader:
    def __init__(self, apply):
        self.apply = apply
        self.count = {"ok": 0, "create": 0, "update": 0}

    def ensure(self, path, find, fields):
        """Make one object match; return its id, or None if a dry run would create it."""
        # Filters on a related object end in _id (site_id); the field itself doesn't (site).
        want = {**{k: v for k, v in find.items() if not k.endswith("_id")}, **fields}
        label = f"{path.split('/')[1]:11} {want.get('name') or want.get('prefix') or want.get('address') or want.get('start_address')}"
        found = [] if None in find.values() else call("GET", f"{path}/?" + urllib.parse.urlencode(find))["results"]
        if len(found) > 1:
            sys.exit(f"{label}: {len(found)} matches in NetBox, expected at most one")
        if not found:
            self.count["create"] += 1
            print(f"create  {label}")
            return call("POST", f"{path}/", want)["id"] if self.apply else None
        diff = {k: v for k, v in fields.items() if flat(found[0].get(k)) != v}
        if diff:
            self.count["update"] += 1
            print(f"update  {label}: " + ", ".join(f"{k} {flat(found[0].get(k))!r} -> {v!r}" for k, v in diff.items()))
            if self.apply:
                call("PATCH", f"{path}/{found[0]['id']}/", diff)
        else:
            self.count["ok"] += 1
        return found[0]["id"]


def load(data, apply):
    nb = Loader(apply)
    site = nb.ensure("dcim/sites", {"slug": data["site"].lower()}, {"name": data["site"], "status": "active"})
    role = nb.ensure("ipam/roles", {"slug": "dhcp-pool"}, {"name": "DHCP pool"})
    scope = {"scope_type": "dcim.site", "scope_id": site}
    nb.ensure("ipam/prefixes", {"prefix": data["supernet"]},
              {"status": "container", "description": f"{data['site']} network", **scope})
    keep = {"ipam/vlans": set(), "ipam/prefixes": {data["supernet"]}, "ipam/ip-ranges": set()}

    for v in data["vlans"]:
        bits = v["prefix"].split("/")[1]
        status, text = v.get("status", "active"), v.get("description", "")
        vlan = nb.ensure("ipam/vlans", {"vid": v["vid"], "site_id": site},
                         {"name": v["name"], "site": site, "status": status, "description": text})
        nb.ensure("ipam/prefixes", {"prefix": v["prefix"]},
                  {"status": status, "vlan": vlan, "description": v["name"], **scope})
        nb.ensure("ipam/ip-addresses", {"address": f"{v['gateway']}/{bits}"},
                  {"status": status, "description": f"OPNsense, {v['name']} gateway"})
        keep["ipam/vlans"].add(v["vid"])
        keep["ipam/prefixes"].add(v["prefix"])
        if "dhcp" in v:
            start, end = (f"{a}/{bits}" for a in v["dhcp"])
            nb.ensure("ipam/ip-ranges", {"start_address": start},
                      {"end_address": end, "status": "active", "role": role, "description": f"{v['name']} DHCP pool"})
            keep["ipam/ip-ranges"].add(start)
    for p in data.get("other_prefixes", []):
        nb.ensure("ipam/prefixes", {"prefix": p["prefix"]}, {"status": "active", "description": p["description"]})
        keep["ipam/prefixes"].add(p["prefix"])

    for path, key in (("ipam/vlans", "vid"), ("ipam/prefixes", "prefix"), ("ipam/ip-ranges", "start_address")):
        for o in call("GET", f"{path}/?limit=1000")["results"]:
            if o[key] not in keep[path]:
                print(f"extra   {path.split('/')[1]:11} {o['display']} (not in the file; left alone)")
    return nb.count


def main():
    if sys.argv[1:] not in ([], ["--apply"]):
        sys.exit(__doc__)
    apply = bool(sys.argv[1:])
    data = yaml.safe_load(pathlib.Path(__file__).with_name("network.yml").read_text())
    count = load(data, apply)
    print(f"{count['ok']} already right, {count['create']} to create, {count['update']} to update"
          if not apply else f"created {count['create']}, updated {count['update']}, already right {count['ok']}")
    if apply:
        print("\nreading back:")
        again = load(data, False)
        if again["create"] or again["update"]:
            sys.exit("FAILED: NetBox does not match the file")
        print(f"PASS: all {again['ok']} objects match the file")


main()
