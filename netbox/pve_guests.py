#!/usr/bin/env python3
"""List every guest on the Proxmox hosts, read-only, over the API.

Hosts and tokens come from ~/.netbox-pve-tokens, one "name address user@realm!id=secret"
per line. Run directly it prints a table without MAC addresses or public IPs.
A host that does not answer is reported as not checked, never as having no guests.
"""
import ipaddress
import json
import os
import pathlib
import re
import ssl
import sys
import urllib.error
import urllib.request

CTX = ssl.create_default_context()
CTX.check_hostname, CTX.verify_mode = False, ssl.CERT_NONE  # self-signed, on MGMT


def hosts():
    for line in pathlib.Path("~/.netbox-pve-tokens").expanduser().read_text().splitlines():
        if line.strip():
            yield line.split(maxsplit=2)


def get(address, auth, path):
    base = os.environ.get("PVE_URL", "https://{}:8006").format(address)
    req = urllib.request.Request(f"{base}/api2/json/{path}", headers={"Authorization": f"PVEAPIToken={auth}"})
    with urllib.request.urlopen(req, timeout=20, context=CTX) as r:
        return json.load(r)["data"]


def options(text):
    """'virtio=AA:BB,bridge=vmbr0,tag=20' -> dict"""
    return dict(p.split("=", 1) for p in str(text).split(",") if "=" in p)


def disk_gb(conf):
    """Size of every disk in the config. (The API's maxdisk is only the boot disk.)"""
    total = 0
    for key, value in conf.items():
        size = options(value).get("size", "")
        if (re.fullmatch(r"((scsi|virtio|sata|ide|mp)\d+|rootfs)", key) and "media=cdrom" not in str(value)
                and re.fullmatch(r"\d+(\.\d+)?[MGT]", size)):
            total += float(size[:-1]) * {"M": 1 / 1024, "G": 1, "T": 1024}[size[-1]]
    return round(total)


def live_addresses(kind, data):
    """{mac: ["10.0.0.1/24", ...]} from the guest agent (qemu) or the host (lxc)."""
    found = {}
    if kind == "qemu":
        for nic in (data or {}).get("result", []):
            for ip in nic.get("ip-addresses", []):
                if ip.get("ip-address-type") == "ipv4":
                    found.setdefault(nic.get("hardware-address", "").lower(), []).append(f"{ip['ip-address']}/{ip['prefix']}")
    else:
        for nic in data or []:
            if nic.get("inet"):
                found.setdefault(nic.get("hwaddr", "").lower(), []).append(nic["inet"])
    return found


def guests(address, auth):
    out = []
    for node in (n["node"] for n in get(address, auth, "nodes")):
        for kind in ("qemu", "lxc"):
            for g in get(address, auth, f"nodes/{node}/{kind}"):
                path = f"nodes/{node}/{kind}/{g['vmid']}"
                conf, note, live = get(address, auth, f"{path}/config"), "", {}
                if g["status"] == "running":
                    try:
                        live = live_addresses(kind, get(address, auth, path + (
                            "/agent/network-get-interfaces" if kind == "qemu" else "/interfaces")))
                    except urllib.error.HTTPError as e:
                        note = f"no live addresses: HTTP {e.code} {e.reason}"
                nics = []
                for key in sorted((k for k in conf if re.fullmatch(r"net\d+", k)), key=lambda k: int(k[3:])):
                    o = options(conf[key])
                    mac = o.get("hwaddr") or next((v for v in o.values() if re.fullmatch(r"([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", v)), "")
                    fixed = o.get("ip") or options(conf.get("ipconfig" + key[3:], "")).get("ip")
                    nics.append({"name": key, "mac": mac.lower(), "bridge": o.get("bridge"), "vlan": int(o["tag"]) if "tag" in o else None,
                                 "trunk": "trunks" in o, "configured": fixed, "live": live.get(mac.lower(), [])})
                out.append({"host": node, "vmid": int(g["vmid"]), "kind": kind, "name": g.get("name"),
                            "status": g["status"], "template": bool(conf.get("template")),
                            "vcpus": int(conf.get("cores", g.get("cpus", 1))) * int(conf.get("sockets", 1)),
                            "memory_mb": int(g.get("maxmem", 0)) // 2**20, "disk_gb": disk_gb(conf), "onboot": bool(int(conf.get("onboot", 0))),
                            "nics": nics, "note": note})
    return sorted(out, key=lambda g: g["vmid"])


def bridge_cards(address, auth):
    """{bridge: physical card} for one host."""
    node = get(address, auth, "nodes")[0]["node"]
    cards = {}
    for i in get(address, auth, f"nodes/{node}/network"):
        ports = str(i.get("bridge_ports") or "").split()
        if i.get("type") == "bridge" and ports:
            cards[i["iface"]] = ports[0]
    return cards


def collect():
    """(guests, {host: reason}) where the dict names the hosts that could not be checked."""
    found, failed = [], {}
    for name, address, auth in hosts():
        try:
            found += guests(address, auth)
        except (urllib.error.URLError, OSError, KeyError, ValueError) as e:
            failed[name] = f"{type(e).__name__}: {e}"
    return found, failed


def is_off(why):
    """True if the host didn't answer at all. An HTTP error, such as a bad token, is an answer."""
    return why.split(":")[0] in ("URLError", "TimeoutError", "ConnectionResetError")


def shown(ip):
    return ip if ip == "dhcp" or ipaddress.ip_interface(ip).is_private else "(public)"


def main():
    found, failed = collect()
    for g in found:
        print(f"{g['host']} {g['vmid']} {g['kind']} {g['name']} {'template' if g['template'] else g['status']} "
              f"cpu={g['vcpus']} mem={g['memory_mb']} disk={g['disk_gb']}" + (f"  [{g['note']}]" if g["note"] else ""))
        for n in g["nics"]:
            print(f"    {n['name']} {n['bridge']} vlan={n['vlan'] or '-'}{' trunk' if n['trunk'] else ''} "
                  f"set={shown(n['configured']) if n['configured'] else '-'} live={' '.join(map(shown, n['live'])) or '-'}")
    print(f"{len(found)} guests, templates included")
    for name, why in failed.items():
        print(f"NOT CHECKED {name}: {why}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
