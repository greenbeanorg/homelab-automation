#!/usr/bin/env python3
"""Load switch ports, network cables and UPS power from cables.yml into NetBox.

  load-cables.py            show what would change; writes nothing
  load-cables.py --apply    create and update, then read everything back
  load-cables.py --check    exit 1 if anything differs (used by drift-check.sh)

Run load-hosts.py first. Never deletes or moves a cable: if a port is already cabled to
something else it prints CONFLICT, and the old cable has to be removed by hand.
"""
import pathlib

import nb
import pve_guests
import yaml

HERE = pathlib.Path(__file__).parent
DATA = yaml.safe_load((HERE / "cables.yml").read_text())
MACHINES = yaml.safe_load((HERE / "hosts.yml").read_text())
HOSTS, OFF = MACHINES["devices"], MACHINES.get("off_on_purpose") or {}
IF, PORT, OUTLET = "dcim/interfaces", "dcim/power-ports", "dcim/power-outlets"
KIND = {IF: "dcim.interface", PORT: "dcim.powerport", OUTLET: "dcim.poweroutlet"}


class Cables(nb.Loader):
    def __init__(self, apply):
        super().__init__(apply)
        self.problems, self.used, self.cables = 0, {}, set()
        self.device = {d["name"]: d["id"] for d in nb.call("GET", "dcim/devices/?limit=1000")["results"]}
        self.vlan = {v["vid"]: v["id"] for v in nb.call("GET", "ipam/vlans/?limit=1000")["results"]}
        named = set(DATA["switches"]) | set(DATA["power"]) | {m for ms in DATA["power"].values() for m in ms}
        named |= {p["to"].split("/")[0] for s in DATA["switches"].values() for p in s["ports"].values() if "to" in p}
        if named - set(self.device):
            raise SystemExit(f"not in NetBox: {sorted(named - set(self.device))}. Run load-hosts.py --apply first")

    def port(self, path, device, name, **fields):
        return self.ensure(path, {"device_id": self.device[device], "name": name},
                           {"device": self.device[device], **fields}, device)

    def cable(self, a_path, a, a_name, b_path, b, b_name):
        label = f"{a_name} -- {b_name}"
        for end in (a_name, b_name):
            if self.used.setdefault(end, label) != label:
                raise SystemExit(f"cables.yml uses {end} twice: {self.used[end]} and {label}")
        # In a dry run a port may not exist yet; the end that does is still checked.
        connected, wrong = 0, False
        for path, port, name, peer_path, peer in ((a_path, a, a_name, b_path, b), (b_path, b, b_name, a_path, a)):
            obj = self.seen[path, port] if port else {}
            if not obj.get("cable"):
                continue
            connected += 1
            self.cables.add(obj["cable"]["id"])
            if [(obj["link_peers_type"], p["id"]) for p in obj.get("link_peers") or []] != [(KIND[peer_path], peer)]:
                wrong = True
                other = ", ".join(f"{p['device']['name']} {p['name']}" for p in obj.get("link_peers") or []) or "nothing"
                print(f"CONFLICT cable {label}: {name} is already cabled to {other} in NetBox")
        if wrong:
            self.problems += 1
            return
        if connected:
            self.count["ok"] += 1
            return
        self.count["create"] += 1
        print(f"create  cable       {label}")
        if self.apply:
            nb.call("POST", "dcim/cables/", {
                "a_terminations": [{"object_type": KIND[a_path], "object_id": a}],
                "b_terminations": [{"object_type": KIND[b_path], "object_id": b}], "status": "connected"})


def load(apply, cards, off):
    c = Cables(apply)
    ports = {}
    for switch, s in DATA["switches"].items():
        for name, p in s["ports"].items():
            tagged = sorted(c.vlan[v] for v in p.get("tagged", []))
            untagged = c.vlan[p["untagged"]] if "untagged" in p else None
            ports[switch, name] = c.port(
                IF, switch, name, type=p.get("type", s["type"]), description=p.get("note", ""),
                mode="tagged" if tagged else "access" if untagged else None, untagged_vlan=untagged, tagged_vlans=tagged)

    for switch, s in DATA["switches"].items():
        for name, p in s["ports"].items():
            if "to" not in p:
                continue
            machine, _, port = p["to"].partition("/")
            if machine in DATA["switches"]:
                if (machine, port) not in ports:
                    raise SystemExit(f"{switch} {name}: {machine} has no port {port!r} in cables.yml")
                far, port_id = port, ports[machine, port]
            elif HOSTS[machine]["role"] == "Hypervisor":
                far = cards.get(machine, {}).get(port or "vmbr0")
                if not far and machine in OFF and machine in off:
                    # Its cable stays as recorded, and must not be listed as extra below.
                    recorded = c.seen.get((IF, ports[switch, name]), {}).get("cable")
                    if recorded:
                        c.cables.add(recorded["id"])
                    print(f"SKIPPED {switch} {name}: {machine} is off on purpose")
                    continue
                if not far:
                    c.problems += 1
                    print(f"NOT CHECKED {switch} {name}: could not read {port or 'vmbr0'} on {machine}")
                    continue
                port_id = c.port(IF, machine, far, type=s["type"] if machine == "wu" else "1000base-t")
            else:
                far = port or "lan"
                port_id = c.port(IF, machine, far) if HOSTS[machine].get("address") != "none" else \
                    c.port(IF, machine, far, type="other")
            c.cable(IF, ports[switch, name], f"{switch} {name}", IF, port_id, f"{machine} {far}")

    for ups, machines in DATA["power"].items():
        for m in machines:
            outlet = c.port(OUTLET, ups, m)
            plug = c.port(PORT, m, "power")
            c.cable(PORT, plug, f"{m} power", OUTLET, outlet, f"{ups} {m}")
    for o in nb.call("GET", "dcim/cables/?limit=1000")["results"]:
        if o["id"] not in c.cables and not apply and not c.problems:
            ends = [" + ".join(f"{t['object']['device']['name']} {t['object']['name']}" for t in o[side])
                    for side in ("a_terminations", "b_terminations")]
            c.extra("cable", " -- ".join(ends) + " (not in cables.yml; left alone)")
    return c.count, c.problems


def read_cards():
    """({host: {bridge: card}}, {hosts that didn't answer at all})"""
    cards, off = {}, set()
    for name, address, auth in pve_guests.hosts():
        try:
            cards[name] = pve_guests.bridge_cards(address, auth)
        except (OSError, KeyError, IndexError, ValueError) as e:
            why = f"{type(e).__name__}: {e}"
            if pve_guests.is_off(why):
                off.add(name)
            if name not in off or name not in OFF:
                print(f"{name}: {why}")
    return cards, off


if __name__ == "__main__":
    CARDS, NO_ANSWER = read_cards()
    nb.run(lambda apply: load(apply, CARDS, NO_ANSWER), __doc__)
