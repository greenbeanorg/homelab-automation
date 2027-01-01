#!/usr/bin/env python3
"""Load machines and guests into NetBox: hosts.yml, the Ansible inventories and Proxmox.

  load-hosts.py            show what would change; writes nothing
  load-hosts.py --apply    create and update, then read everything back
  load-hosts.py --check     exit 1 if anything differs (used by drift-check.sh)

Run load-network.py first. Never deletes: leftovers are listed as "extra". Where a guest's
real address disagrees with Ansible it prints CONFLICT and leaves that address alone.
Descriptions, comments and tags are never touched, so they are safe to edit in NetBox.
"""
import ipaddress
import pathlib

import nb
import pve_guests
import yaml

HERE = pathlib.Path(__file__).parent
INVENTORIES = ["ansible/node-exporter/inventory.yml", "dns/extra-hosts.yml", "lab-fleet/power-inventory.yml"]
NETWORK = yaml.safe_load((HERE / "network.yml").read_text())
HOSTS = yaml.safe_load((HERE / "hosts.yml").read_text())
OFF = HOSTS.get("off_on_purpose") or {}
HOME = ipaddress.ip_network(NETWORK["supernet"])
VLANS = {ipaddress.ip_network(v["prefix"]): v["vid"] for v in NETWORK["vlans"]}
NETS = [*VLANS, *(ipaddress.ip_network(p["prefix"]) for p in NETWORK["other_prefixes"])]
NATIVE = 10  # untagged on vmbr0


def slug(text):
    return "-".join("".join(c if c.isalnum() else " " for c in text.lower()).split())


def inventory():
    """{name: address} from every "hosts:" block in the Ansible inventories."""
    found = {}

    def walk(node):
        for key, value in (node or {}).items():
            if key == "hosts":
                for name, settings in (value or {}).items():
                    address = (settings or {}).get("ansible_host")
                    if address and found.setdefault(name, address) != address:
                        raise SystemExit(f"{name}: inventories disagree, {found[name]} and {address}")
            elif isinstance(value, dict):
                walk(value)
    for rel in INVENTORIES:
        walk(yaml.safe_load((HERE.parent / rel).read_text()))
    return found


def with_length(address):
    """10.79.20.30 -> 10.79.20.30/24, from the prefix it belongs to."""
    ip = ipaddress.ip_address(address)
    net = next((n for n in NETS if ip in n), None)
    if net is None:
        raise SystemExit(f"{address} is in no known prefix")
    return f"{ip}/{net.prefixlen}"


def vid_of(address):
    return next((vid for net, vid in VLANS.items() if ipaddress.ip_interface(address).ip in net), None)


class Hosts(nb.Loader):
    def __init__(self, apply, known):
        super().__init__(apply)
        self.known, self.problems, self.wanted = known, 0, set()
        self.cache = {}
        self.disputed = set()
        self.vlan = {v["vid"]: v["id"] for v in nb.call("GET", "ipam/vlans/?limit=1000")["results"]}
        missing = set(VLANS.values()) - set(self.vlan)
        if missing:
            raise SystemExit(f"VLANs {sorted(missing)} are not in NetBox: run load-network.py --apply first")

    def named(self, path, name, **fields):
        key = (path, slug(name))
        if key not in self.cache:
            self.cache[key] = self.ensure(path, {"slug": slug(name)}, {"name": name, **fields})
        return self.cache[key]

    def problem(self, text):
        self.problems += 1
        self.disputed.add(text.split(":")[0])
        print(f"CONFLICT {text}")

    def address(self, address, kind, port, name, dhcp=False):
        """Put an address on a port. Looked up without its length, so a wrong length is corrected."""
        self.wanted.add(address)
        found = nb.call("GET", f"ipam/ip-addresses/?address={address.split('/')[0]}")["results"]
        owner = found[0]["assigned_object_id"] if found else None
        if owner and (owner, found[0]["assigned_object_type"]) != (port, kind):
            holder = found[0]["assigned_object"]
            holder = (holder.get("virtual_machine") or holder.get("device") or holder)["display"]
            return self.problem(f"{name}: {address} already belongs to {holder} in NetBox")
        fields = {"address": address, "status": "dhcp" if dhcp else "active",
                  "assigned_object_type": kind, "assigned_object_id": port}
        if name in self.known and self.known[name] == address.split("/")[0]:
            fields["dns_name"] = f"{name}.greenbean.org"
        return self.ensure("ipam/ip-addresses", {"address": address.split("/")[0]}, fields, name)

    def primary(self, path, owner, ip, name):
        if owner and ip and nb.flat(self.seen[path, owner].get("primary_ip4")) != ip:
            if self.apply:
                nb.call("PATCH", f"{path}/{owner}/", {"primary_ip4": ip})
            if (path, owner) not in self.created:
                self.count["update"] += 1
                print(f"update  {path.split('/')[1]:11} {name}: primary address")

    def device(self, name, d, site):
        make = self.named("dcim/manufacturers", d["make"])
        model = self.ensure("dcim/device-types", {"slug": slug(f"{d['make']} {d['model']}")},
                            {"model": d["model"], "manufacturer": make, "u_height": 0.0})
        device = self.ensure("dcim/devices", {"name": name}, {
            "device_type": model, "role": self.named("dcim/device-roles", d["role"]), "site": site, "status": "active"})
        if d.get("address") == "none":
            return device
        port = self.ensure("dcim/interfaces", {"device_id": device, "name": d.get("port", "lan")},
                           {"device": device, "type": "bridge" if "port" in d else "other"}, name)
        address = with_length(self.known.get(name) or d["address"])
        self.primary("dcim/devices", device, self.address(address, "dcim.interface", port, name, d.get("dhcp", False)), name)
        return device

    def guest(self, name, fields, ports):
        """ports: [(name, extra fields, [(address, dhcp)])]; the first address of the first port
        that has one is primary, unless Ansible names another."""
        guest = self.ensure("virtualization/virtual-machines", {"name": name}, fields)
        first = None
        for port_name, extra, addresses in ports:
            port = self.ensure("virtualization/interfaces", {"virtual_machine_id": guest, "name": port_name},
                               {"virtual_machine": guest, **extra}, name)
            for address, dhcp in addresses:
                ip = self.address(address, "virtualization.vminterface", port, name, dhcp)
                if first is None or address.split("/")[0] == self.known.get(name):
                    first = ip
        self.primary("virtualization/virtual-machines", guest, first, name)


def guest_ports(g, known, problem):
    """Work out each port's VLAN and addresses, checking them against Ansible."""
    ports, home = [], []
    for n in g["nics"]:
        vid = n["vlan"] or (NATIVE if n["bridge"] == "vmbr0" else None)
        extra = {"mode": None, "untagged_vlan": None}
        if vid:
            extra = {"mode": "tagged-all" if n["trunk"] else "access", "untagged_vlan": vid}
        fixed = n["configured"] if n["configured"] not in (None, "dhcp") else None
        found = n["live"] or ([fixed] if fixed else [])
        inside = [a for a in found if ipaddress.ip_interface(a).ip in HOME]
        home += inside
        ports.append((n["name"], extra, [(a, n["configured"] == "dhcp") for a in inside]))
    want = known.get(g["name"])
    if not home and want:  # nothing reported: trust Ansible, on the port in the right VLAN
        address = with_length(want)
        port = next((p for p in ports if p[1]["untagged_vlan"] == vid_of(address)), ports[0] if ports else None)
        if port:
            port[2].append((address, False))
    elif want and want not in [a.split("/")[0] for a in home]:
        problem(f"{g['name']}: Ansible says {want}, Proxmox says {', '.join(home)}")
        ports = [(name, extra, []) for name, extra, _ in ports]
    for a in home:
        if a != with_length(a.split("/")[0]):
            problem(f"{g['name']}: {a} has the wrong prefix length, expected {with_length(a.split('/')[0])}")
            ports = [(name, extra, [x for x in addresses if x[0] != a]) for name, extra, addresses in ports]
    return ports


def load(apply, guests, failed):
    known = {**HOSTS["guest_addresses"], **inventory()}
    h = Hosts(apply, known)
    home = h.ensure("dcim/sites", {"slug": slug(NETWORK["site"])}, {"name": NETWORK["site"]})
    devices = {name: h.device(name, d, home) for name, d in HOSTS["devices"].items()}
    names = set()

    for g in guests:
        if g["template"]:
            continue
        if g["name"] in names:
            h.problem(f"{g['name']}: two guests have this name; skipped VMID {g['vmid']} on {g['host']}")
            continue
        names.add(g["name"])
        kind = h.named("virtualization/virtual-machine-types", "Proxmox VM" if g["kind"] == "qemu" else "Proxmox container")
        ports = [(name, {**extra, "untagged_vlan": h.vlan.get(extra["untagged_vlan"])}, a)
                 for name, extra, a in guest_ports(g, known, h.problem)]
        h.guest(g["name"], {
            "virtual_machine_type": kind, "device": devices[g["host"]], "site": home,
            "status": "active" if g["status"] == "running" else "offline",
            "start_on_boot": "on" if g["onboot"] else "off", "vcpus": g["vcpus"], "memory": g["memory_mb"],
            "disk": g["disk_gb"] * 1000, "custom_fields": {"vmid": g["vmid"]}}, ports)

    for name, o in HOSTS["other_guests"].items():
        names.add(name)
        fields = {"virtual_machine_type": h.named("virtualization/virtual-machine-types", o["type"]), "status": o["status"],
                  "site": home if "machine" in o else h.named("dcim/sites", o["site"]), "device": devices.get(o.get("machine"))}
        if "vcpus" in o:
            fields.update(vcpus=o["vcpus"], memory=o["memory_mb"], disk=o["disk_gb"] * 1000)
        address = with_length(known.get(name) or o["address"])
        vid = vid_of(address)
        h.guest(name, fields, [(o["port"], {"mode": "access" if vid else None, "untagged_vlan": h.vlan.get(vid)},
                                [(address, False)])])

    for vm in nb.call("GET", "virtualization/virtual-machines/?limit=1000")["results"]:
        on = (vm["device"] or {}).get("name")
        if vm["name"] not in names and on not in failed:
            h.extra("guest", f"{vm['name']} on {on} (not on that host any more; left alone)")
    for d in nb.call("GET", "dcim/devices/?limit=1000")["results"]:
        if d["name"] not in devices:
            h.extra("device", f"{d['name']} (not in hosts.yml; left alone)")
    for ip in nb.call("GET", "ipam/ip-addresses/?limit=1000")["results"]:
        owner = ip["assigned_object"] or {}
        machine = (owner.get("virtual_machine") or owner.get("device") or {}).get("name")
        if machine in (names | set(devices)) - h.disputed and ip["address"] not in h.wanted:
            h.extra("address", f"{ip['address']} on {machine} (no longer in use there; left alone)")
    for g in guests:
        if g["status"] == "running" and not g["template"] and g["name"] not in known:
            print(f"note    guest       {g['name']} is running but in no Ansible inventory")
    for host, why in failed.items():
        if host in OFF and pve_guests.is_off(why):
            print(f"SKIPPED {host}: off on purpose, {OFF[host]}")
            continue
        h.problems += 1
        print(f"NOT CHECKED {host}: {why}")
    for host in OFF:
        if host not in failed:
            h.problems += 1
            print(f"BACK ON {host}: see off_on_purpose in hosts.yml, then remove it there")
    return h.count, h.problems


if __name__ == "__main__":
    UNKNOWN = set(OFF) - {name for name, _, _ in pve_guests.hosts()}
    if UNKNOWN:
        raise SystemExit(f"off_on_purpose in hosts.yml: {sorted(UNKNOWN)} not in ~/.netbox-pve-tokens")
    FOUND, FAILED = pve_guests.collect()
    nb.run(lambda apply: load(apply, FOUND, FAILED), __doc__)
