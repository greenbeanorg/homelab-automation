#!/usr/bin/env python3
"""Generate the "Homelab Network" and "Homelab Disks" dashboards.

  python3 gen-fleet-dashboards.py provisioning/dashboards/json /tmp/chk-fleet.yml

First argument: output directory (JSON, committed). Second: scratch file with every query as a
recording rule, for `promtool check rules` (not committed). Standard library only.
"""
import json
import sys

# Size of the TrueNAS pool in bytes: used + avail from `zfs list -Hp -o used,avail tank`.
# node_exporter can't see it: ZFS reports each dataset as "its own data + pool free space", and three
# tank datasets are unreadable to the exporter. 0 = unknown: the dashboard shows free space only.
# TankSpaceLow in prometheus/rules/homelab.yml uses the same number: change both if the pool grows.
TANK_BYTES = 28910055114112

DS = {"type": "prometheus", "uid": "prometheus"}
A = {"blue": "#0000AA", "green": "#00AA00", "cyan": "#00AAAA", "lgray": "#AAAAAA", "dgray": "#555555",
     "bblue": "#5555FF", "bgreen": "#55FF55", "bcyan": "#55FFFF", "bred": "#FF5555", "yellow": "#FFFF55",
     "purple": "#AA55FF"}
IN, OUT = A["cyan"], A["purple"]      # download / read, upload / write

HOST_ROWS = 23      # node_exporter targets + headroom
RUNNING_ROWS = 24   # running guests + headroom
GUEST_ROWS = 43     # all guests, stopped ones included
FS_ROWS = 36        # filesystems and pools; longer tables scroll
TOP = 8             # lines per graph

# ---- Building blocks -------------------------------------------------------------------
class Page:
    def __init__(self): self.panels, self.y = [], 0
    def add(self, *panels, h):
        for p in panels:
            p["id"] = len(self.panels) + 1
            p["gridPos"].update(y=self.y, h=h)
            self.panels.append(p)
        self.y += h
    def row(self, title):
        self.add({"type": "row", "title": title, "collapsed": False, "panels": [], "gridPos": {"x": 0, "w": 24}}, h=1)

def thr(*steps):
    return {"mode": "absolute", "steps": [{"color": c, "value": v} for v, c in steps]}
PCT = thr((None, A["bblue"]), (60, A["bcyan"]), (75, A["yellow"]), (90, A["bred"]))

def tgt(expr, ref="A", legend=None, table=False, instant=False):
    t = {"datasource": DS, "expr": expr, "refId": ref}
    if legend: t["legendFormat"] = legend
    if table: t["format"] = "table"
    if table or instant: t.update(instant=True, range=False)
    return t

def stat(title, expr, x, w, unit, legend=None, colour=None, thresholds=None, desc=""):
    return {"type": "stat", "title": title, "description": desc, "datasource": DS, "gridPos": {"x": x, "w": w},
            "targets": [tgt(expr, legend=legend, instant=True)],
            "fieldConfig": {"defaults": {"unit": unit, "noValue": "no data", "color": {"mode": "thresholds"},
                                         "thresholds": thresholds or thr((None, colour))}, "overrides": []},
            "options": {"colorMode": "value", "graphMode": "none", "justifyMode": "center", "wideLayout": True,
                        "textMode": "value_and_name" if legend else "value",
                        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}}}

def graph(title, targets, x, w, unit, colours=None, desc="", mx=None):
    d = {"unit": unit, "min": 0, "color": {"mode": "palette-classic-by-name"},
         "custom": {"lineWidth": 2, "fillOpacity": 8, "showPoints": "never", "spanNulls": 180000}}
    if mx: d["max"] = mx
    return {"type": "timeseries", "title": title, "description": desc, "datasource": DS, "interval": "1m",
            "gridPos": {"x": x, "w": w}, "targets": targets,
            "fieldConfig": {"defaults": d, "overrides": [
                {"matcher": {"id": "byName", "options": n},
                 "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": c}}]}
                for n, c in (colours or {}).items()]},
            "options": {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                        "tooltip": {"mode": "multi", "sort": "desc"}}}

def top_graph(title, rate, total, keys, legend, x, unit, desc="", mx=None):
    """Graph only the TOP busiest series of the whole time range, so the lines don't swap mid-graph."""
    return graph(title, [tgt(f"({rate}) and on ({keys}) topk({TOP}, {total})", legend=legend)], x, 12, unit,
                 desc=desc or f"The {TOP} busiest over the selected time range.", mx=mx)

def table(title, columns, sort, extra=None, desc=""):
    """columns: (name, expr or label, options). A label column has no expression of its own."""
    targets, rename, index, hidden, overrides = [], {}, {}, {"Time": True}, []
    for i, (name, src, o) in enumerate(columns):
        if o.get("label"):
            field = src
        else:
            ref = chr(65 + len(targets))
            targets.append(tgt(src, ref, table=True))
            field = f"Value #{ref}"
        if name is None:
            hidden[field] = True
            continue
        rename[field], index[field] = name, i
        props = [{"id": k, "value": o[k]} for k in ("unit", "decimals", "min", "max", "mappings", "links") if k in o]
        if "width" in o: props.append({"id": "custom.width", "value": o["width"]})
        if o.get("hide"): props.append({"id": "custom.hidden", "value": True})
        if "bar" in o:      # LCD bar, scaled to the largest value in the column
            props += [{"id": "custom.cellOptions", "value": {"type": "gauge", "mode": "lcd", "valueDisplayMode": "text"}},
                      {"id": "color", "value": {"mode": "fixed", "fixedColor": o["bar"]}}]
        if "thresholds" in o:
            cell = {"type": "gauge", "mode": "lcd", "valueDisplayMode": "text"} if o.get("max") else {"type": "color-text"}
            props += [{"id": "custom.cellOptions", "value": cell}, {"id": "thresholds", "value": o["thresholds"]},
                      {"id": "color", "value": {"mode": "thresholds"}}]
        if props: overrides.append({"matcher": {"id": "byName", "options": name}, "properties": props})
    return {"type": "table", "title": title, "description": desc, "datasource": DS, "gridPos": {"x": 0, "w": 24},
            "targets": targets,
            "transformations": [{"id": "merge", "options": {}},
                                {"id": "organize", "options": {"excludeByName": hidden, "indexByName": index, "renameByName": rename}},
                                {"id": "sortBy", "options": {"sort": [{"field": sort, "desc": True}]}}],
            "fieldConfig": {"defaults": {"fieldMinMax": True, "custom": {"align": "auto", "filterable": True}}, "overrides": overrides},
            "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}}}

def fit_h(rows): return max(4, -(-(rows * 36 + 92) // 38))
LABEL = {"label": True}
STATE = {"width": 100, "thresholds": thr((None, A["dgray"]), (1, A["bgreen"])),
         "mappings": [{"type": "value", "options": {"1": {"text": "running"}, "0": {"text": "stopped"}}}]}
FULL = [{"title": "Open ${__data.fields.Host} in Node Exporter Full",
         "url": "/d/rYdddlPWk/node-exporter-full?var-job=node&var-nodename=${__data.fields.Hostname}&var-node=${__data.fields.Host}"}]
HOST_COLS = [("Host", "instance", {"label": True, "width": 130, "links": FULL}),
             ("Hostname", "nodename", {"label": True, "hide": True})]
UNAME = (None, 'max by (instance, nodename) (node_uname_info{job="node"})', {})

# ---- Shared queries --------------------------------------------------------------------
G = '{id=~"qemu/.*|lxc/.*"}'
NAMES = f"max by (instance, id, name) (pve_guest_info{G})"
def guest(metric, fn, window, scale="", at=""):
    return f"{scale}max by (instance, id) ({fn}({metric}{G}[{window}]{at})) * on (instance, id) group_left (name) {NAMES}"
GUEST_COLS = [("Guest", "name", LABEL), ("Node", "instance", LABEL), ("ID", "id", LABEL)]
GUEST_LEGEND = "{{name}} ({{instance}})"

# ======================================= Network =========================================
net = Page()
# Real NICs only. Bridges, taps, veths, VLAN sub-interfaces and tunnels carry the same bytes again.
NIC = 'job="node",device=~"eth[0-9]+|en[opsx][0-9a-z]+|end[0-9]+|nic[0-9]+|wl[0-9a-z]+|vtnet[0-9]+|vio[0-9]+|(em|ig[bc]|ix|re)[0-9]+"'
def host_net(direction, fn, window, scale="", at=""):
    return f"{scale}sum by (instance) ({fn}(node_network_{direction}_bytes_total{{{NIC}}}[{window}]{at}))"
def wan(direction, fn, window, scale=""):
    return f'{scale}sum({fn}(node_network_{direction}_bytes_total{{instance="opnsense",device="vtnet1"}}[{window}]))'
RX, TX = "receive", "transmit"
G_RX, G_TX = "pve_network_receive_bytes_total", "pve_network_transmit_bytes_total"

net.row("Now")
net.add(
    stat("WAN download", wan(RX, "rate", "5m", "8 * "), 0, 4, "bps", colour=A["bcyan"]),
    stat("WAN upload", wan(TX, "rate", "5m", "8 * "), 4, 4, "bps", colour=A["purple"]),
    stat("Downloaded", wan(RX, "increase", "$__range"), 8, 4, "decbytes", colour=A["bcyan"], desc="WAN total over the selected time range."),
    stat("Uploaded", wan(TX, "increase", "$__range"), 12, 4, "decbytes", colour=A["purple"], desc="WAN total over the selected time range."),
    stat("Busiest machine", f'topk(1, {host_net(RX, "rate", "5m", "8 * ")} + {host_net(TX, "rate", "5m", "8 * ")})',
         16, 4, "bps", legend="{{instance}}", colour=A["bgreen"], desc="In + out, last 5 minutes."),
    stat("Busiest guest", f'topk(1, ({guest(G_RX, "rate", "5m", "8 * ")}) + ({guest(G_TX, "rate", "5m", "8 * ")}))',
         20, 4, "bps", legend="{{name}}", colour=A["bgreen"], desc="In + out, last 5 minutes."), h=4)
net.add(graph("Internet (OPNsense WAN)", [tgt(wan(RX, "rate", "$__rate_interval", "8 * "), "A", "Download"),
                                          tgt(wan(TX, "rate", "$__rate_interval", "8 * "), "B", "Upload")],
              0, 24, "bps", {"Download": IN, "Upload": OUT}), h=7)

net.row("Machines (node_exporter)")
net.add(*[top_graph(t, host_net(d, "rate", "$__rate_interval", "8 * "), host_net(d, "increase", "$__range", at=" @ end()"),
                    "instance", "{{instance}}", x, "bps") for t, d, x in (("Receiving", RX, 0), ("Sending", TX, 12))], h=9)
net.add(table("Every machine", HOST_COLS + [
    UNAME,
    ("In now", host_net(RX, "rate", "5m", "8 * "), {"unit": "bps", "min": 0, "bar": IN}),
    ("Out now", host_net(TX, "rate", "5m", "8 * "), {"unit": "bps", "min": 0, "bar": OUT}),
    ("In total", host_net(RX, "increase", "$__range"), {"unit": "decbytes", "min": 0, "bar": IN}),
    ("Out total", host_net(TX, "increase", "$__range"), {"unit": "decbytes", "min": 0, "bar": OUT}),
    ("Fastest link", f"8 * max by (instance) (node_network_speed_bytes{{{NIC}}} > 0)", {"unit": "bps", "width": 110}),
    ("Errors", " + ".join(f"sum by (instance) (increase(node_network_{d}_errs_total{{{NIC}}}[$__range]))" for d in (RX, TX)),
     {"decimals": 0, "width": 90, "thresholds": thr((None, A["dgray"]), (1, A["yellow"]), (100, A["bred"]))}),
], "In total", desc="Totals cover the selected time range. Physical NICs only. A Proxmox host's numbers include its guests' "
   "traffic to other machines, and OPNsense counts routed traffic once in and once out. "
   "Fastest link is blank for VMs. Click a host for Node Exporter Full."), h=fit_h(HOST_ROWS))

net.row("VMs and containers (Proxmox)")
net.add(*[top_graph(t, guest(m, "rate", "$__rate_interval", "8 * "), guest(m, "increase", "$__range", at=" @ end()"),
                    "instance, id", GUEST_LEGEND, x, "bps") for t, m, x in (("Receiving", G_RX, 0), ("Sending", G_TX, 12))], h=9)
UP = f" and on (instance, id) (pve_up{G} == 1)"
net.add(table("Every running guest", GUEST_COLS + [
    ("In now", f'({guest(G_RX, "rate", "5m", "8 * ")}){UP}', {"unit": "bps", "min": 0, "bar": IN}),
    ("Out now", f'({guest(G_TX, "rate", "5m", "8 * ")}){UP}', {"unit": "bps", "min": 0, "bar": OUT}),
    ("In total", f'({guest(G_RX, "increase", "$__range")}){UP}', {"unit": "decbytes", "min": 0, "bar": IN}),
    ("Out total", f'({guest(G_TX, "increase", "$__range")}){UP}', {"unit": "decbytes", "min": 0, "bar": OUT}),
], "In total", desc="Measured by Proxmox at the virtual NIC, so guests without node_exporter are here too. "
   "Totals cover the selected time range."), h=fit_h(RUNNING_ROWS))

# ======================================== Disks ==========================================
disk = Page()
# Plain filesystems: one row per mount. NFS and fuse mounts are left out (the server reports them), as are EFI partitions.
FS = ('job="node",fstype!~"tmpfs|devtmpfs|overlay|squashfs|devfs|nullfs|fdescfs|linprocfs|linsysfs|procfs|ramfs|efivarfs|'
      'nfs.*|fuse.*|vfat|msdosfs|iso9660|zfs"')
ZFS = 'job="node",fstype="zfs"'
def plain(expr): return f'label_replace({expr}, "what", "$1", "mountpoint", "(.*)")'
def fs_size(): return plain(f"max by (instance, mountpoint) (node_filesystem_size_bytes{{{FS}}})")
def fs_free(at=""): return plain(f"max by (instance, mountpoint) (node_filesystem_avail_bytes{{{FS}}}{at})")
# ZFS: one row per pool. A dataset's "size" is its own data + the pool's free space, so
# pool used = sum of (size - avail) over its datasets, and pool free = any dataset's avail.
def by_pool(agg, expr): return f'{agg} by (instance, what) (label_replace({expr}, "what", "zpool $1", "device", "([^/]+).*"))'
def pool_free(at=""): return by_pool("max", f"node_filesystem_avail_bytes{{{ZFS}}}{at}")
# (tank is left out: with unreadable datasets that sum is too small, and blank is better than wrong)
SEEN = ZFS + ',device!~"tank(/.*)?"'
POOL_USED = by_pool("sum", f"max by (instance, device) (node_filesystem_size_bytes{{{SEEN}}} - node_filesystem_avail_bytes{{{SEEN}}})")
TANK_FREE = 'max(node_filesystem_avail_bytes{job="node",instance="truenas",mountpoint="/mnt/tank"})'
if TANK_BYTES:
    TANK = f'max by (instance, what) (label_replace({TANK_BYTES} - node_filesystem_avail_bytes{{job="node",instance="truenas",mountpoint="/mnt/tank"}}, "what", "zpool tank", "", ""))'
    POOL_USED = f"({TANK} or {POOL_USED})"
KEEP = "sum without (mountpoint)"     # drop the label that only plain filesystems have
def either(a, b): return f"{KEEP} ({a}) or {b}"
fs_used = f"{fs_size()} - {fs_free()}"
POOL_SIZE = f"({POOL_USED} + {pool_free()})"
FS_PCT = either(f"100 * (1 - {fs_free()} / {fs_size()})", f"100 * {POOL_USED} / {POOL_SIZE}")
FREE_7D = either(f"{fs_free(' offset 7d')} - {fs_free()}", f"({pool_free(' offset 7d')} - {pool_free()})")

ST = '{id=~"storage/.*"}'
def store(expr): return f'label_replace({expr}, "store", "$1", "id", "storage/(.*)")'
ST_PCT = store(f"100 * max by (id) (pve_disk_usage_bytes{ST}) / (max by (id) (pve_disk_size_bytes{ST}) > 0)")

# Whole disks only, not partitions or LVM. Containers are skipped: they can report their host's disks.
DEV = 'job="node",instance!~"farnum|ns1|ns2",device=~"sd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme[0-9]+n[0-9]+|mmcblk[0-9]+"'
def host_io(what, fn, window, at=""): return f"sum by (instance) ({fn}(node_disk_{what}_bytes_total{{{DEV}}}[{window}]{at}))"
def busy(fn, window, at=""): return f"100 * max by (instance) ({fn}(node_disk_io_time_seconds_total{{{DEV}}}[{window}]{at}))"
G_RD, G_WR = "pve_disk_read_bytes_total", "pve_disk_written_bytes_total"

disk.row("Now")
disk.add(
    stat("Fullest filesystem", f"topk(1, {FS_PCT})", 0, 6, "percent", legend="{{instance}} {{what}}", thresholds=PCT),
    stat("Fullest Proxmox storage", f"topk(1, {ST_PCT})", 6, 6, "percent", legend="{{store}}", thresholds=PCT),
    stat("tank used", f"100 * (1 - {TANK_FREE} / {TANK_BYTES})", 12, 4, "percent", thresholds=PCT) if TANK_BYTES else
    stat("tank free", TANK_FREE, 12, 4, "bytes", colour=A["bcyan"], desc="Set TANK_BYTES in gen-fleet-dashboards.py to show percent used."),
    stat("Busiest machine", f'topk(1, {host_io("read", "rate", "5m")} + {host_io("written", "rate", "5m")})', 16, 4, "Bps",
         legend="{{instance}}", colour=A["bgreen"], desc="Read + write, last 5 minutes."),
    stat("Busiest guest", f'topk(1, ({guest(G_RD, "rate", "5m")}) + ({guest(G_WR, "rate", "5m")}))', 20, 4, "Bps",
         legend="{{name}}", colour=A["bgreen"], desc="Read + write, last 5 minutes."), h=4)

disk.row("Space")
disk.add(table("Every filesystem and ZFS pool", [
    ("Host", "instance", {"label": True, "width": 130}), ("Filesystem", "what", LABEL),
    ("Used %", FS_PCT, {"unit": "percent", "decimals": 0, "min": 0, "max": 100, "thresholds": PCT}),
    ("Used", either(fs_used, POOL_USED), {"unit": "bytes", "width": 120}),
    ("Free", either(fs_free(), pool_free()), {"unit": "bytes", "width": 120}),
    ("Size", either(fs_size(), POOL_SIZE), {"unit": "bytes", "width": 120}),
    ("Growth, 7 days", FREE_7D, {"unit": "bytes", "width": 140}),
], "Used %", desc="ZFS is one row per pool. Pool use counts mounted datasets, so snapshots and VM zvols are missed; free space is exact. "
   "NFS mounts and EFI partitions are left out."), h=fit_h(FS_ROWS))
SZ, US = f"max by (id) (pve_disk_size_bytes{ST}) > 0", f"max by (id) (pve_disk_usage_bytes{ST})"
disk.add(table("Proxmox storage", [
    ("Storage", "store", LABEL), (None, "id", {"label": True}),
    ("Used %", ST_PCT, {"unit": "percent", "decimals": 0, "min": 0, "max": 100, "thresholds": PCT}),
    ("Used", store(f"{US} and ({SZ})"), {"unit": "bytes", "width": 120}),
    ("Free", store(f"({SZ}) - {US}"), {"unit": "bytes", "width": 120}),
    ("Size", store(SZ), {"unit": "bytes", "width": 120}),
], "Used %", desc="node/storage, from the Proxmox API."), h=fit_h(14))

disk.row("Machines: reads and writes (node_exporter)")
disk.add(*[top_graph(t, host_io(w, "rate", "$__rate_interval"), host_io(w, "increase", "$__range", " @ end()"),
                     "instance", "{{instance}}", x, "Bps") for t, w, x in (("Reading", "read", 0), ("Writing", "written", 12))], h=9)
disk.add(graph("Disk busy (worst disk per machine)", [tgt(busy("rate", "$__rate_interval"), legend="{{instance}}")], 0, 24, "percent", mx=100,
               desc="Share of time the busiest disk had work queued. Near 100% on a hard drive means it's the bottleneck; "
                    "SSDs and NVMe can sit high and still have headroom."), h=8)

disk.row("VMs and containers (Proxmox)")
disk.add(*[top_graph(t, guest(m, "rate", "$__rate_interval"), guest(m, "increase", "$__range", at=" @ end()"),
                     "instance, id", GUEST_LEGEND, x, "Bps") for t, m, x in (("Reading", G_RD, 0), ("Writing", G_WR, 12))], h=9)
def named(expr): return f"max by (instance, id) ({expr}) * on (instance, id) group_left (name) {NAMES}"
disk.add(table("Every guest", GUEST_COLS + [
    ("State", named(f"pve_up{G}"), STATE),
    ("Disk size", named(f"pve_disk_size_bytes{G} > 0"), {"unit": "bytes", "width": 110}),
    ("Used (LXC only)", named('pve_disk_usage_bytes{id=~"lxc/.*"} > 0'), {"unit": "bytes", "width": 130}),
    ("Read now", guest(G_RD, "rate", "5m"), {"unit": "Bps", "min": 0, "bar": IN}),
    ("Write now", guest(G_WR, "rate", "5m"), {"unit": "Bps", "min": 0, "bar": OUT}),
    ("Read total", guest(G_RD, "increase", "$__range"), {"unit": "bytes", "min": 0, "bar": IN}),
    ("Written total", guest(G_WR, "increase", "$__range"), {"unit": "bytes", "min": 0, "bar": OUT}),
], "Written total", desc="Proxmox can't see inside a VM's disk, so space used is for containers only; VMs with node_exporter are in the "
   "filesystem table above. Disk size is the boot disk. Drives passed through to TrueNAS don't count here."), h=fit_h(GUEST_ROWS))

# ---- Write ------------------------------------------------------------------------------
if __name__ == "__main__":
    out, rules, n = sys.argv[1], sys.argv[2], 0
    with open(rules, "w") as f:
        f.write("groups:\n- name: check\n  rules:\n")
        for uid, title, page in (("homelab-network", "Homelab Network", net), ("homelab-disks", "Homelab Disks", disk)):
            dash = {"uid": uid, "title": title, "tags": ["homelab", "fleet"], "timezone": "browser", "refresh": "1m",
                    "time": {"from": "now-24h", "to": "now"}, "schemaVersion": 39, "version": 1, "editable": True, "graphTooltip": 1,
                    "links": [{"type": "dashboards", "tags": ["homelab"], "asDropdown": False, "includeVars": False,
                               "keepTime": True, "title": "", "icon": "external link", "targetBlank": False}],
                    "panels": page.panels, "templating": {"list": []}, "annotations": {"list": []}}
            with open(f"{out}/{uid}.json", "w") as j:
                json.dump(dash, j, indent=2)
                j.write("\n")
            exprs = [t["expr"] for p in page.panels for t in p.get("targets", [])]
            for e in exprs:
                e = e.replace("$__rate_interval", "5m").replace("$__range", "24h")
                f.write(f"  - record: chk_{n}\n    expr: {json.dumps(e)}\n"); n += 1
            print(f"{uid}: {len(page.panels)} panels, {len(exprs)} queries")
