import json
DS = {"type": "prometheus", "uid": "prometheus"}
# Classic 16-colour VGA/ANSI palette (BBS era). Status keeps its meaning: bright green / yellow / bright red.
A = {"blue": "#0000AA", "green": "#00AA00", "cyan": "#00AAAA", "red": "#AA0000", "magenta": "#AA00AA",
     "lgray": "#AAAAAA", "dgray": "#555555", "bblue": "#5555FF", "bgreen": "#55FF55", "bcyan": "#55FFFF",
     "bred": "#FF5555", "bmagenta": "#FF55FF", "yellow": "#FFFF55", "white": "#FFFFFF", "purple": "#AA55FF"}
GREEN, AMBER, ORANGE, RED = A["bgreen"], A["yellow"], A["yellow"], A["bred"]
pid = 0
def nid():
    global pid; pid += 1; return pid
def tgt(expr, ref, legend=None, instant=False, fmt=None):
    t = {"datasource": DS, "expr": expr, "refId": ref}
    if legend: t["legendFormat"] = legend
    if instant: t.update(instant=True, range=False)
    if fmt: t["format"] = fmt
    return t
def thr(*steps):
    return {"mode": "absolute", "steps": [{"color": c, "value": v} for v, c in steps]}

def stat(title, expr, x, y, w=3, h=3, unit="none", thresholds=None, mappings=None, desc="", graph="none"):
    return {"id": nid(), "type": "stat", "title": title, "description": desc, "datasource": DS,
            "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "targets": [tgt(expr, "A", instant=(graph == "none"))],
            "fieldConfig": {"defaults": {"unit": unit, "thresholds": thresholds or thr((None, GREEN)),
                                          "mappings": mappings or [], "color": {"mode": "thresholds"}}, "overrides": []},
            "options": {"colorMode": "value", "graphMode": graph, "justifyMode": "center", "wideLayout": True,
                        "textMode": "value", "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}}}

def ts(title, expr, legend, x, w, unit, desc="", mx=None):
    d = {"unit": unit, "color": {"mode": "palette-classic-by-name"},
         "custom": {"lineWidth": 2, "fillOpacity": 0, "showPoints": "never", "spanNulls": True}}
    if mx is not None: d["max"] = mx; d["min"] = 0
    return {"id": nid(), "type": "timeseries", "title": title, "description": desc, "datasource": DS,
            "gridPos": {"x": x, "y": y, "w": w, "h": 9},
            "targets": [tgt(expr, "A", legend=legend)] if isinstance(expr, str) else expr,
            "fieldConfig": {"defaults": d, "overrides": []},
            "options": {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                        "tooltip": {"mode": "multi", "sort": "desc"}}}

def fit_h(rows):
    px = rows * 36 + 36 + 48
    return max(4, -(-(px + 8) // 38))

PHYS_ROWS = 9      # 8 physical machines + 1 headroom
VIRT_ROWS = 16     # 14 VMs / containers / cloud hosts with node_exporter + 2 headroom — bump when you add one
GUEST_ROWS = 43    # 32 guests on 2026-12-10 + 5 headroom + 6 for old copies while guests move to dority — bump when you add guests

def row(title, y):
    return {"id": nid(), "type": "row", "title": title, "collapsed": False, "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}

panels = []
y = 0
import pyfiglet
art = pyfiglet.figlet_format("GREENBEAN", font="ansi_shadow").rstrip("\n").split("\n")
# One colour per banner row, top to bottom. To switch back, set ramp = RAMP_ORIGINAL.
RAMP_ORIGINAL = [A["magenta"], A["purple"], A["bmagenta"], A["bblue"], A["cyan"], A["bcyan"]]
RAMP_BEAN = ["#007A00", "#22CC22", "#99FF99", A["white"], A["lgray"], A["dgray"]]  # dark green down to dark grey
ramp = RAMP_BEAN
lines = "".join(f'<span style="color:{ramp[i % len(ramp)]}">{l}</span>\n' for i, l in enumerate(art))
banner_html = ('<pre style="font-family:monospace;font-size:0.66vw;line-height:1.05;margin:0;padding-top:max(0px,calc(100px - 2.4vw));background:none;border:none">'
               + lines +
               f'<span style="color:{A["dgray"]}">░▒▓</span><span style="color:{A["lgray"]}"> greenbean.org :: homelab ops :: '
               f'</span><span style="color:{A["bcyan"]}">prometheus</span><span style="color:{A["lgray"]}"> / </span>'
               f'<span style="color:{A["bmagenta"]}">grafana</span><span style="color:{A["dgray"]}"> ▓▒░</span></pre>')
panels.append({"id": nid(), "type": "text", "title": "", "transparent": True,
               "gridPos": {"x": 0, "y": y, "w": 9, "h": 6},
               "options": {"mode": "html", "content": banner_html}})
# Fleet tiles sit to the right of the logo: inventory on top, problems below.
zero_good = thr((None, GREEN), (1, RED))
# Off on purpose, so not counted in the red tiles: Skep lab nodes, plus anything parked here.
# REMOVE tasks.greenbean.org from this line when the site comes back.
EXPECTED_UP = 'role!="skep",instance!~"https://tasks[.]greenbean[.]org"'
neutral_m = thr((None, A["bcyan"]))
neutral_c = thr((None, A["bcyan"]))
panels += [
    stat("Hosts monitored", 'count(up{job="node"})', 9, y, w=5, thresholds=neutral_m),
    stat("Targets down", f'count(up{{{EXPECTED_UP}}} == 0) or vector(0)', 9, y + 3, w=5, thresholds=zero_good,
         desc="Targets Prometheus cannot scrape. Scrape failing, not necessarily host down. Skips Skep lab nodes."),
    stat("Alerts firing", f'count(ALERTS{{alertstate="firing",alertname!="Watchdog",{EXPECTED_UP}}}) or vector(0)', 19, y + 3, w=5, thresholds=zero_good),
    stat("Probes failing", f'count(probe_success{{{EXPECTED_UP}}} == 0) or vector(0)', 14, y + 3, w=5, thresholds=zero_good,
         desc="Blackbox HTTP / ICMP / DNS probes currently failing. Skips Skep nodes and parked sites."),
    stat("Guests running", 'count(pve_up{id=~"qemu/.*|lxc/.*"} == 1)', 14, y, w=5, thresholds=neutral_c),
    stat("UPS power", 'max(network_ups_tools_ups_status{flag="OB"})', 19, y, w=5,
         thresholds=thr((None, GREEN), (1, RED)),
         mappings=[{"type": "value", "options": {"0": {"text": "On mains", "color": GREEN},
                                                 "1": {"text": "ON BATTERY", "color": RED}}}]),
]
y += 6
panels.append(row("Edge & power", y)); y += 1
wan = ts("OPNsense WAN throughput",
       [tgt('8 * rate(node_network_receive_bytes_total{instance="opnsense",device="vtnet1"}[$__rate_interval])', "A", legend="Download"),
        tgt('8 * rate(node_network_transmit_bytes_total{instance="opnsense",device="vtnet1"}[$__rate_interval])', "B", legend="Upload")],
       None, 0, 12, "bps", desc="vtnet1 = WAN on the OPNsense VM.")
wan["gridPos"]["h"] = 7
wan["fieldConfig"]["defaults"]["custom"].update({"fillOpacity": 18, "gradientMode": "opacity"})
wan["fieldConfig"]["overrides"] = [
    {"matcher": {"id": "byName", "options": "Download"}, "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": A["cyan"]}}]},
    {"matcher": {"id": "byName", "options": "Upload"}, "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": A["purple"]}}]},
]
panels.append(wan)
def single(title, expr, legend, x, w, unit, color, desc=""):
    pnl = ts(title, expr, legend, x, w, unit, desc=desc)
    pnl["gridPos"]["h"] = 7
    pnl["fieldConfig"]["defaults"]["color"] = {"mode": "fixed", "fixedColor": color}
    pnl["fieldConfig"]["defaults"]["custom"].update({"fillOpacity": 18, "gradientMode": "opacity"})
    pnl["options"]["legend"]["showLegend"] = False
    return pnl
def per_ups(title, expr, x, w, unit, desc=""):
    # One line per UPS, with the same colour for each UPS in every panel.
    named = f"max by (instance) ({expr})"
    for inst, name, _, _ in UPSES:
        named = f'label_replace({named}, "ups", "{name}", "instance", "{inst}")'
    pnl = single(title, named, "{{ups}}", x, w, unit, A["cyan"], desc=desc)
    pnl["fieldConfig"]["defaults"]["custom"].update({"fillOpacity": 0, "gradientMode": "none"})
    pnl["options"]["legend"]["showLegend"] = True
    pnl["fieldConfig"]["overrides"] = [
        {"matcher": {"id": "byName", "options": name},
         "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": colour}}]}
        for name, colour in zip([u[1] for u in UPSES], (A["cyan"], A["purple"], A["lgray"]))]
    return pnl
UPSES = [  # instance, title, rated watts, what it powers
    ("office-apc", "Office APC", 600, "wu, ODROID-C5, XU4, Mac mini, CRS310 + ONT, TL-SG108"),
    ("office-cyberpower", "Office CyberPower", 1000, "garrett, bullock"),
    ("pi2b-ups", "Sunroom CyberPower", 1000, "swearengen / TrueNAS, pi2b, TL-SG108E, EAP610, YoLink hub"),
]
# Draw = load % x rated watts, one term per UPS because the ratings differ.
UPS_WATTS = " or ".join(f'network_ups_tools_ups_load{{instance="{inst}"}} * {watts} / 100' for inst, _, watts, _ in UPSES)
panels.append(per_ups("UPS draw (approx)", UPS_WATTS, 12, 6, "watt",
                     desc="Load % x rated watts. Load comes in 1% steps: 10 W on the CyberPowers, 6 W on the APC."))
panels.append(per_ups("UPS input voltage", "network_ups_tools_input_voltage", 18, 6, "volt",
                     desc="Mains voltage seen by the UPS. Dips = brownouts / sags."))
y += 7

# ---- One row per UPS (added 2026-12-19) ----
panels.append(row("UPS", y)); y += 1
def ups_tile(title, expr, x, w, unit="none", thresholds=None, mappings=None, desc=""):
    # -1 = no reading: shown in grey, so a dead NUT server never looks healthy
    nodata = {"type": "value", "options": {"-1": {"text": "no data", "color": A["lgray"]}}}
    return stat(title, f"({expr}) or vector(-1)", x, y, w=w, unit=unit, thresholds=thresholds,
                mappings=[nodata] + (mappings or []), desc=desc)
for inst, name, watts, powers in UPSES:
    sel = f'instance="{inst}"'
    panels += [
        ups_tile(name, f'max(network_ups_tools_ups_status{{{sel},flag="OB"}})', 0, 6, thresholds=thr((None, GREEN), (1, RED)),
                 mappings=[{"type": "value", "options": {"0": {"text": "On mains", "color": GREEN},
                                                         "1": {"text": "ON BATTERY", "color": RED}}}],
                 desc="Powers: " + powers),
        ups_tile("Battery", f"max(network_ups_tools_battery_charge{{{sel}}})", 6, 4, "percent",
                 thr((None, RED), (30, ORANGE), (60, GREEN))),
        ups_tile("Runtime", f"max(network_ups_tools_battery_runtime{{{sel}}})", 10, 5, "s",
                 thr((None, RED), (600, ORANGE), (1200, GREEN)), desc="Estimated time on battery at the current load."),
        ups_tile("Load", f"max(network_ups_tools_ups_load{{{sel}}})", 15, 4, "percent",
                 thr((None, GREEN), (60, ORANGE), (80, RED))),
        ups_tile("Draw (approx)", f"max(network_ups_tools_ups_load{{{sel}}}) * {watts} / 100", 19, 5, "watt",
                 thr((None, A["bcyan"])), desc=f"Load x {watts} W rating. Load is reported in 1% steps."),
    ]
    y += 3

# ---- Temperatures (added 2026-12-20) ----
# Intel hosts report through coretemp, the ARM boards through a thermal zone.
# Containers are skipped: they report their host's sensors (farnum, ns1: swearengen; ns2: dority).
panels.append(row("Temperatures", y)); y += 1
CPU_TEMP = ('max by (instance) (node_hwmon_temp_celsius{{instance!~"farnum|ns1|ns2",chip=~"platform_coretemp_.*"{0}}})'
            ' or max by (instance) (node_thermal_zone_temp{{instance!~"farnum|ns1|ns2",type=~"soc_thermal|cpu.*"{0}}})')
HDD_TEMP = 'max by (instance) (node_hwmon_temp_celsius{instance="truenas",chip=~"target.*"})'
NVME_TEMP = 'max by (instance) (node_hwmon_temp_celsius{instance!~"farnum|ns1|ns2",chip=~"nvme_.*",sensor="temp1"})'
CPU_TEMP += ' or max by (instance) (node_thermal_temperature_celsius{{sensor=~"PMU2? tdie.*"{0}}})'
TEMP_HOSTS = [("swearengen", A["cyan"]), ("garrett", A["purple"]), ("wu", A["lgray"]), ("dority", A["yellow"]),
              ("pi2b", A["bblue"]), ("odroidxu4", A["green"]), ("odroidc5", "#AA5500"), ("mac-mini-m4", "#FF5555")]
# Every physical machine is in TEMP_HOSTS, so it also decides which host table a target lands in.
PHYSICAL = "|".join(h for h, _ in TEMP_HOSTS)
# Two rows: the four Proxmox hosts, then the small boards and the drives.
for i, (h, _) in enumerate(TEMP_HOSTS):
    if i == 4: y += 3
    panels.append(ups_tile(h, "max(" + CPU_TEMP.format(f',instance="{h}"') + ")", i * 6 if i < 4 else (i - 4) * 4, 6 if i < 4 else 4, "celsius",
                           thr((None, GREEN), (75, ORANGE), (85, RED)), desc="CPU temperature, hottest sensor."))
panels += [
    ups_tile("tank drives", f"max({HDD_TEMP})", 16, 4, "celsius", thr((None, GREEN), (45, ORANGE), (50, RED)),
             desc="Hottest of the four 10 TB drives."),
    ups_tile("NVMe", f"max({NVME_TEMP})", 20, 4, "celsius", thr((None, GREEN), (65, ORANGE), (75, RED)),
             desc="Hottest NVMe drive in the Proxmox hosts."),
]
y += 3
def temp_timeline(x):
    # One row per machine, colour = temperature. Yellow and red match the tiles (75 / 85 C).
    return {"id": nid(), "type": "state-timeline", "title": "CPU temperature", "datasource": DS,
            "description": "Hottest CPU sensor per machine. Darker = cooler; yellow from 75 C, red from 85 C.",
            "gridPos": {"x": x, "y": y, "w": 12, "h": 8},
            "targets": [tgt(CPU_TEMP.format(""), "A", legend="{{instance}}")],
            "fieldConfig": {"defaults": {"unit": "celsius", "decimals": 0, "color": {"mode": "thresholds"},
                "thresholds": thr((None, A["blue"]), (40, A["bblue"]), (50, A["cyan"]), (60, A["bcyan"]), (75, A["yellow"]), (85, A["bred"])),
                "custom": {"fillOpacity": 90, "lineWidth": 0}}, "overrides": []},
            "options": {"showValue": "never", "mergeValues": False, "rowHeight": 0.85, "alignValue": "left",
                        "legend": {"showLegend": True, "displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "single"}}}
def temp_graph(title, targets, x, colours, desc):
    pnl = ts(title, targets, None, x, 12, "celsius", desc=desc)
    pnl["gridPos"]["h"] = 8
    pnl["fieldConfig"]["overrides"] = [
        {"matcher": {"id": "byName", "options": n},
         "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": c}}]} for n, c in colours]
    return pnl
panels += [
    temp_timeline(0),
    temp_graph("Drive temperature", [tgt(HDD_TEMP, "A", legend="tank (hottest)"),
                                     tgt(NVME_TEMP, "B", legend="{{instance}} NVMe"),
                                     tgt('max by (instance) (node_thermal_temperature_celsius{instance="mac-mini-m4",sensor=~"NAND.*"})', "C", legend="{{instance}} NVMe")], 12,
               [("tank (hottest)", "#AA5500")] + [(h + " NVMe", c) for h, c in TEMP_HOSTS[:4]] + [("mac-mini-m4 NVMe", "#FF5555")],
               "Hottest tank drive, and the NVMe drive in each Proxmox host."),
]
y += 8

# ---- Backups & storage (added 2026-12-11) ----
panels.append(row("Backups & storage", y)); y += 1
def novalue(p, text):
    # Grafana paints "No data" in the tile's base threshold colour (green here), which reads as
    # good news. Instead make the query return -1 when the metric is absent and map -1 to grey text.
    t = p["targets"][0]
    t["expr"] = "(" + t["expr"] + ") or vector(-1)"
    p["fieldConfig"]["defaults"]["mappings"] = [
        {"type": "value", "options": {"-1": {"text": text, "color": A["lgray"]}}}] + p["fieldConfig"]["defaults"]["mappings"]
    return p
panels += [
    novalue(stat("Last backup", 'time() - max(restic_job_last_success_timestamp_seconds{task="backup"})', 0, y, w=4,
                 unit="dtdurations", thresholds=thr((None, A["bgreen"]), (26 * 3600, A["bred"])),
                 desc="Time since the last SUCCESSFUL nightly restic backup (TrueNAS cron 00:00)."), "no data"),
    novalue(stat("Last check", 'time() - max(restic_job_last_success_timestamp_seconds{task="check"})', 4, y, w=4,
                 unit="dtdurations", thresholds=thr((None, A["bgreen"]), (8 * 86400, A["bred"])),
                 desc="Time since the last successful restic check --read-data (Sundays 03:00)."), "not run yet"),
    novalue(stat("Backup duration", 'max(restic_job_last_duration_seconds{task="backup"})', 8, y, w=4,
                 unit="dtdurations", thresholds=thr((None, A["bcyan"])),
                 desc="Wall-clock time of the last backup run, success or not."), "no data"),
    novalue(stat("Prune", 'max(restic_prune_last_exit_code)', 12, y, w=4,
                 thresholds=thr((None, A["bgreen"]), (1, A["bred"])),
                 mappings=[{"type": "value", "options": {"0": {"text": "OK", "color": A["bgreen"]}}},
                           {"type": "range", "options": {"from": 1, "to": 255, "result": {"text": "FAILED", "color": A["bred"]}}}],
                 desc="Exit code of the last restic forget --prune. The backup script exits 0 even if this fails."), "no data"),
    novalue(stat("tank pool", 'max(node_zfs_zpool_state{instance="truenas",zpool="tank",state="online"})', 16, y, w=4,
                 thresholds=thr((None, A["bred"]), (1, A["bgreen"])),
                 mappings=[{"type": "value", "options": {"1": {"text": "ONLINE", "color": A["bgreen"]},
                                                         "0": {"text": "NOT ONLINE", "color": A["bred"]}}}]), "no data"),
    novalue(stat("Backup repo disk", '100 * (1 - max(node_filesystem_avail_bytes{instance="kk1",mountpoint="/"}) / max(node_filesystem_size_bytes{instance="kk1",mountpoint="/"}))',
                 20, y, w=4, unit="percent", graph="area",
                 thresholds=thr((None, A["bblue"]), (75, A["yellow"]), (90, A["bred"])),
                 desc="Root disk on kk1, where the restic repository lives (it filled on 2026-12-03)."), "no data"),
]
y += 3

# ---- Host table ------------------------------------------------------------
panels.append(row("Hosts", y)); y += 1
def host_targets(sel):
    # sel = instance matcher, e.g. instance=~"wu|dority"
    mem = (f'100 * (1 - max by (instance) (node_memory_MemAvailable_bytes{{{sel}}}) / max by (instance) (node_memory_MemTotal_bytes{{{sel}}}))'
           f' or 100 * (1 - (max by (instance) (node_memory_free_bytes{{{sel}}}) + max by (instance) (node_memory_inactive_bytes{{{sel}}}))'
           f' / max by (instance) (node_memory_size_bytes{{{sel}}}))'
           f' or 100 * (1 - (max by (instance) (node_memory_free_bytes{{{sel}}}) + max by (instance) (node_memory_inactive_bytes{{{sel}}}))'
           f' / max by (instance) (node_memory_total_bytes{{{sel}}}))')
    return [
        tgt(f'max by (instance, nodename, sysname) (node_uname_info{{job="node",{sel}}})', "A", instant=True, fmt="table"),
        tgt(f'max by (instance) (up{{job="node",{sel}}})', "B", instant=True, fmt="table"),
        tgt(f'100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{{job="node",mode="idle",{sel}}}[5m])))', "C", instant=True, fmt="table"),
        tgt(mem, "D", instant=True, fmt="table"),
        tgt(f'100 * (1 - max by (instance) (node_filesystem_avail_bytes{{job="node",mountpoint="/",{sel}}}) / max by (instance) (node_filesystem_size_bytes{{job="node",mountpoint="/",{sel}}}))', "E", instant=True, fmt="table"),
        tgt(f'max by (instance) (node_load1{{job="node",{sel}}})', "F", instant=True, fmt="table"),
        tgt(f'max by (instance) (time() - node_boot_time_seconds{{job="node",{sel}}})', "G", instant=True, fmt="table"),
    ]
pct_gauge = lambda name: {"matcher": {"id": "byName", "options": name}, "properties": [
    {"id": "unit", "value": "percent"}, {"id": "decimals", "value": 0}, {"id": "min", "value": 0}, {"id": "max", "value": 100},
    {"id": "custom.cellOptions", "value": {"type": "gauge", "mode": "lcd", "valueDisplayMode": "text"}},
    {"id": "thresholds", "value": thr((None, A["bblue"]), (60, A["bcyan"]), (75, A["yellow"]), (90, A["bred"]))}, {"id": "color", "value": {"mode": "thresholds"}}]}
def host_table(title, sel, rows, desc):
    return {
        "id": nid(), "type": "table", "title": title, "datasource": DS,
        "description": desc + " Click a host for its Node Exporter Full dashboard.",
        "gridPos": {"x": 0, "y": y, "w": 24, "h": fit_h(rows)}, "targets": host_targets(sel),
        "transformations": [
            {"id": "merge", "options": {}},
            {"id": "organize", "options": {
                "excludeByName": {"Time": True, "Value #A": True},
                "indexByName": {"instance": 0, "sysname": 1, "nodename": 2, "Value #B": 3, "Value #C": 4,
                                "Value #D": 5, "Value #E": 6, "Value #F": 7, "Value #G": 8},
                "renameByName": {"instance": "Host", "sysname": "OS", "nodename": "Hostname", "Value #B": "Status",
                                 "Value #C": "CPU", "Value #D": "Memory", "Value #E": "Root disk",
                                 "Value #F": "Load 1m", "Value #G": "Uptime"}}},
            {"id": "sortBy", "options": {"sort": [{"field": "Host"}]}},
        ],
        "fieldConfig": {"defaults": {"custom": {"align": "auto", "filterable": False}}, "overrides": [
            {"matcher": {"id": "byName", "options": "Host"}, "properties": [
                {"id": "links", "value": [{"title": "Open ${__data.fields.Host} in Node Exporter Full",
                  "url": "/d/rYdddlPWk/node-exporter-full?var-job=node&var-nodename=${__data.fields.Hostname}&var-node=${__data.fields.Host}"}]},
                {"id": "custom.width", "value": 130}]},
            {"matcher": {"id": "byName", "options": "Hostname"}, "properties": [{"id": "custom.hidden", "value": True}]},
            {"matcher": {"id": "byName", "options": "OS"}, "properties": [{"id": "custom.width", "value": 110}]},
            {"matcher": {"id": "byName", "options": "Status"}, "properties": [
                {"id": "mappings", "value": [{"type": "value", "options": {
                    "1": {"text": "● UP", "color": GREEN}, "0": {"text": "● DOWN", "color": RED}}}]},
                {"id": "custom.cellOptions", "value": {"type": "color-text"}},
                {"id": "custom.width", "value": 100}]},
            pct_gauge("CPU"), pct_gauge("Memory"), pct_gauge("Root disk"),
            {"matcher": {"id": "byName", "options": "Load 1m"}, "properties": [{"id": "decimals", "value": 2}]},
            {"matcher": {"id": "byName", "options": "Uptime"}, "properties": [{"id": "unit", "value": "dtdurations"}]},
        ]},
        "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}},
    }
panels.append(host_table("Physical hosts", f'instance=~"{PHYSICAL}"', PHYS_ROWS, "Physical machines running node_exporter."))
y += fit_h(PHYS_ROWS)
panels.append(host_table("VMs, containers and cloud (from inside the guest)", f'instance!~"{PHYSICAL}"', VIRT_ROWS,
                         "Everything else running node_exporter. Load in a container (farnum, ns1, ns2) can be its Proxmox host's."))
y += fit_h(VIRT_ROWS)

# ---- Proxmox guests ----------------------------------------------------------
panels.append(row("Proxmox guests", y)); y += 1
G = '{id=~"qemu/.*|lxc/.*"}'
pve_targets = [
    tgt(f'max by (instance, id, name, type) (pve_guest_info{G})', "A", instant=True, fmt="table"),
    tgt(f'max by (instance, id) (pve_up{G})', "B", instant=True, fmt="table"),
    tgt(f'100 * max by (instance, id) (pve_cpu_usage_ratio{G})', "C", instant=True, fmt="table"),
    tgt(f'100 * max by (instance, id) (pve_memory_usage_bytes{G}) / max by (instance, id) (pve_memory_size_bytes{G})', "D", instant=True, fmt="table"),
    tgt(f'max by (instance, id) (pve_uptime_seconds{G})', "E", instant=True, fmt="table"),
]
panels.append({
    "id": nid(), "type": "table", "title": "Guests on swearengen, wu, dority and garrett", "datasource": DS,
    "gridPos": {"x": 0, "y": y, "w": 24, "h": fit_h(GUEST_ROWS)}, "targets": pve_targets,
    "transformations": [
        {"id": "merge", "options": {}},
        {"id": "organize", "options": {
            "excludeByName": {"Time": True, "Value #A": True},
            "indexByName": {"instance": 0, "name": 1, "id": 2, "type": 3, "Value #B": 4, "Value #C": 5, "Value #D": 6, "Value #E": 7},
            "renameByName": {"instance": "Node", "name": "Guest", "id": "ID", "type": "Type", "Value #B": "State",
                             "Value #C": "CPU", "Value #D": "Memory", "Value #E": "Uptime"}}},
        {"id": "sortBy", "options": {"sort": [{"field": "Guest"}]}},
        {"id": "sortBy", "options": {"sort": [{"field": "Node"}]}},
    ],
    "fieldConfig": {"defaults": {"custom": {"align": "auto"}}, "overrides": [
        {"matcher": {"id": "byName", "options": "State"}, "properties": [
            {"id": "mappings", "value": [{"type": "value", "options": {
                "1": {"text": "running", "color": GREEN}, "0": {"text": "stopped", "color": A["dgray"]}}}]},
            {"id": "custom.cellOptions", "value": {"type": "color-text"}}, {"id": "custom.width", "value": 100}]},
        pct_gauge("CPU"), pct_gauge("Memory"),
        {"matcher": {"id": "byName", "options": "Uptime"}, "properties": [{"id": "unit", "value": "dtdurations"}]},
    ]},
    "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}},
})

y += fit_h(GUEST_ROWS)
SD = '{id=~"storage/.*"}'
panels.append({
    "id": nid(), "type": "bargauge", "title": "Proxmox storage used", "datasource": DS,
    "description": "Every storage on every Proxmox host, from the PVE API.",
    "gridPos": {"x": 0, "y": y, "w": 24, "h": 7},
    "targets": [tgt(f'label_replace(100 * max by (id) (pve_disk_usage_bytes{SD}) / (max by (id) (pve_disk_size_bytes{SD}) > 0), "store", "$1", "id", "storage/(.*)")',
                    "A", legend="{{store}}", instant=True)],
    "fieldConfig": {"defaults": {"unit": "percent", "decimals": 0, "min": 0, "max": 100, "color": {"mode": "thresholds"},
        "thresholds": thr((None, A["bblue"]), (60, A["bcyan"]), (75, A["yellow"]), (90, A["bred"]))}, "overrides": []},
    "options": {"displayMode": "lcd", "orientation": "horizontal", "valueMode": "color", "namePlacement": "left",
                "showUnfilled": True, "sizing": "auto", "minVizHeight": 10, "maxVizHeight": 24,
                "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}},
})
y += 7
FS = '{job="node",fstype!~"tmpfs|overlay|squashfs|devfs|nullfs|fdescfs|procfs|ramfs"}'
panels.append({
    "id": nid(), "type": "table", "title": "Filesystems filling up (30-day forecast)", "datasource": DS,
    "description": "Filesystems whose free space, at the last 24h's rate, runs out within 30 days. Empty is good.",
    "gridPos": {"x": 0, "y": y, "w": 24, "h": 6},
    "targets": [tgt(f'max by (instance, mountpoint) (node_filesystem_avail_bytes{FS} / -deriv(node_filesystem_avail_bytes{FS}[24h])) / 86400 < 30 > 0',
                    "A", instant=True, fmt="table")],
    "transformations": [{"id": "organize", "options": {"excludeByName": {"Time": True},
        "renameByName": {"instance": "Host", "mountpoint": "Mount", "Value": "Days until full"}}},
        {"id": "sortBy", "options": {"sort": [{"field": "Days until full"}]}}],
    "fieldConfig": {"defaults": {"noValue": "Nothing projected to fill within 30 days", "custom": {"align": "auto"}}, "overrides": [
        {"matcher": {"id": "byName", "options": "Days until full"}, "properties": [
            {"id": "decimals", "value": 1},
            {"id": "custom.cellOptions", "value": {"type": "color-text"}},
            {"id": "thresholds", "value": thr((None, A["bred"]), (7, A["yellow"]), (14, A["bcyan"]))},
            {"id": "color", "value": {"mode": "thresholds"}}]}]},
    "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}},
})
y += 6

# ---- Trends ------------------------------------------------------------------
panels.append(row("Trends", y)); y += 1
panels.append({
    "id": nid(), "type": "state-timeline", "title": "CPU busy per host", "datasource": DS,
    "description": "Each row is a host; colour is CPU busy %. Blue = idle, cyan = working, yellow/red = hot.",
    "gridPos": {"x": 0, "y": y, "w": 24, "h": 11},
    "targets": [tgt('100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{job="node",mode="idle"}[$__rate_interval])))', "A", legend="{{instance}}")],
    "fieldConfig": {"defaults": {"unit": "percent", "decimals": 0, "min": 0, "max": 100, "color": {"mode": "thresholds"},
        "thresholds": thr((None, A["blue"]), (10, A["bblue"]), (40, A["bcyan"]), (75, A["yellow"]), (90, A["bred"])),
        "custom": {"fillOpacity": 90, "lineWidth": 0}}, "overrides": []},
    "options": {"showValue": "never", "mergeValues": False, "rowHeight": 0.85, "alignValue": "left",
                "legend": {"showLegend": True, "displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "single"}},
})
y += 11

# Readable row names for the probe timeline. A target missing here shows its address.
PROBE_NAMES = {
    "https://tasks.greenbean.org": "Tasks (public)",
    "http://wiki.greenbean.org/xwiki/bin/login/XWiki/XWikiLogin": "Wiki",
    "http://10.79.20.111:8000/login/": "NetBox",
    "http://10.79.20.110:32400/identity": "Plex",
    "http://10.79.20.30:8123": "Home Assistant",
    "http://10.79.20.111:3001": "Uptime Kuma",
    "10.79.10.250": "Pi-hole primary",
    "10.79.10.249": "Pi-hole secondary",
    "10.79.10.53": "DNS ns1",
    "10.79.10.54": "DNS ns2",
    "10.79.10.2": "CRS310 core switch",
    "10.79.10.3": "EAP610 access point",
    "10.79.10.6": "TL-SG108E switch",
    "10.79.20.30": "nuttal (ping)",
}
probe_expr = f'label_replace(max by (instance) (probe_success{{{EXPECTED_UP}}}), "name", "$1", "instance", "(.*)")'
for address, name in PROBE_NAMES.items():
    pattern = address.replace(".", "[.]")
    probe_expr = f'label_replace({probe_expr}, "name", "{name}", "instance", "{pattern}")'
# ---- Probes ----------------------------------------------------------------
panels.append(row("Service probes", y)); y += 1
panels.append({
    "id": nid(), "type": "state-timeline", "title": "Blackbox probes (HTTP / ICMP / DNS)", "datasource": DS,
    "gridPos": {"x": 0, "y": y, "w": 24, "h": 9},
    "targets": [tgt(probe_expr, "A", legend="{{name}}")],
    "fieldConfig": {"defaults": {"color": {"mode": "thresholds"}, "thresholds": thr((None, RED), (1, A["green"])),
        "mappings": [{"type": "value", "options": {"0": {"text": "DOWN", "color": RED}, "1": {"text": "UP", "color": A["green"]}}}],
        "custom": {"fillOpacity": 80, "lineWidth": 0}}, "overrides": []},
    "options": {"showValue": "never", "mergeValues": True, "rowHeight": 0.8, "alignValue": "left",
                "legend": {"showLegend": False}, "tooltip": {"mode": "single"}},
})
y += 9
panels.append(stat("tasks.greenbean.org cert", 'min(probe_ssl_earliest_cert_expiry{exposure="public"}) - time()', 0, y, w=5, h=7,
                   unit="dtdurations", thresholds=thr((None, A["bred"]), (7 * 86400, A["yellow"]), (21 * 86400, A["bgreen"])),
                   desc="Time until the public TLS certificate expires (blackbox probe)."))
dns = ts("DNS lookup time per Pi-hole", [tgt('probe_duration_seconds{job="blackbox_dns"}', "A", legend="{{instance}}")],
         None, 5, 19, "s", desc="How long each Pi-hole takes to answer the local-record probe.")
dns["gridPos"]["h"] = 7
dns["fieldConfig"]["defaults"]["custom"].update({"fillOpacity": 10, "gradientMode": "opacity"})
dns["fieldConfig"]["overrides"] = [
    {"matcher": {"id": "byName", "options": "10.79.10.250"}, "properties": [
        {"id": "displayName", "value": "Pi-hole primary (.250)"}, {"id": "color", "value": {"mode": "fixed", "fixedColor": A["cyan"]}}]},
    {"matcher": {"id": "byName", "options": "10.79.10.249"}, "properties": [
        {"id": "displayName", "value": "Pi-hole secondary (.249)"}, {"id": "color", "value": {"mode": "fixed", "fixedColor": A["purple"]}}]},
]
panels.append(dns)
y += 7

dash = {"uid": "homelab-overview", "title": "Homelab Overview", "tags": ["homelab", "fleet"],
        "timezone": "browser", "refresh": "30s", "time": {"from": "now-24h", "to": "now"},
        "schemaVersion": 39, "version": 1, "editable": True, "graphTooltip": 1,
        "panels": panels, "templating": {"list": []}, "annotations": {"list": []}}
import sys
json.dump(dash, open(sys.argv[1], "w"), indent=2)
# emit exprs for promtool syntax check
exprs = []
for p in panels:
    for t in p.get("targets", []): exprs.append(t["expr"].replace("$__rate_interval", "5m"))
with open(sys.argv[2], "w") as f:
    f.write("groups:\n- name: check\n  rules:\n")
    for i, e in enumerate(exprs):
        f.write(f"  - record: chk_{i}\n    expr: {json.dumps(e)}\n")
print(len(panels), "panels,", len(exprs), "queries")
