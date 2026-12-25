#!/usr/bin/env python3
"""Load netbox/network.yml into NetBox: site, VLANs, prefixes, DHCP ranges, gateways.

  load-network.py            show what would change; writes nothing
  load-network.py --apply    create and update, then read everything back
  load-network.py --check   exit 1 if anything differs (used by drift-check.sh)

Never deletes. VLANs, prefixes and ranges that are in NetBox but not in the file are
listed at the end.
"""
import pathlib

import nb
import yaml


def load(data, apply):
    loader = nb.Loader(apply)
    site = loader.ensure("dcim/sites", {"slug": data["site"].lower()}, {"name": data["site"], "status": "active"})
    role = loader.ensure("ipam/roles", {"slug": "dhcp-pool"}, {"name": "DHCP pool"})
    scope = {"scope_type": "dcim.site", "scope_id": site}
    loader.ensure("ipam/prefixes", {"prefix": data["supernet"]},
              {"status": "container", "description": f"{data['site']} network", **scope})
    keep = {"ipam/vlans": set(), "ipam/prefixes": {data["supernet"]}, "ipam/ip-ranges": set()}

    for v in data["vlans"]:
        bits = v["prefix"].split("/")[1]
        status, text = v.get("status", "active"), v.get("description", "")
        vlan = loader.ensure("ipam/vlans", {"vid": v["vid"], "site_id": site},
                         {"name": v["name"], "site": site, "status": status, "description": text})
        loader.ensure("ipam/prefixes", {"prefix": v["prefix"]},
                  {"status": status, "vlan": vlan, "description": v["name"], **scope})
        loader.ensure("ipam/ip-addresses", {"address": f"{v['gateway']}/{bits}"},
                  {"status": "active", "description": f"OPNsense, {v['name']} gateway"})
        keep["ipam/vlans"].add(v["vid"])
        keep["ipam/prefixes"].add(v["prefix"])
        if "dhcp" in v:
            start, end = (f"{a}/{bits}" for a in v["dhcp"])
            loader.ensure("ipam/ip-ranges", {"start_address": start},
                      {"end_address": end, "status": "active", "role": role, "description": f"{v['name']} DHCP pool"})
            keep["ipam/ip-ranges"].add(start)
    for p in data.get("other_prefixes", []):
        loader.ensure("ipam/prefixes", {"prefix": p["prefix"]}, {"status": "active", "description": p["description"]})
        keep["ipam/prefixes"].add(p["prefix"])

    for path, key in (("ipam/vlans", "vid"), ("ipam/prefixes", "prefix"), ("ipam/ip-ranges", "start_address")):
        for o in nb.call("GET", f"{path}/?limit=1000")["results"]:
            if o[key] not in keep[path]:
                loader.extra(path.split("/")[1], f"{o['display']} (not in network.yml; left alone)")
    return loader.count, 0


DATA = yaml.safe_load(pathlib.Path(__file__).with_name("network.yml").read_text())
nb.run(lambda apply: load(DATA, apply), __doc__)
