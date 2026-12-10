import json
DS = {"type": "prometheus", "uid": "prometheus"}
GREEN, AMBER, ORANGE, RED = "#56A64B", "#F2CC0C", "#FF9830", "#E02F44"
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

def stat(title, expr, x, y, w=4, h=4, unit="none", thresholds=None, mappings=None, desc=""):
    return {"id": nid(), "type": "stat", "title": title, "description": desc, "datasource": DS,
            "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "targets": [tgt(expr, "A", instant=True)],
            "fieldConfig": {"defaults": {"unit": unit, "thresholds": thresholds or thr((None, GREEN)),
                                          "mappings": mappings or [], "color": {"mode": "thresholds"}}, "overrides": []},
            "options": {"colorMode": "background", "graphMode": "none", "justifyMode": "center",
                        "textMode": "value", "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}}}

def row(title, y):
    return {"id": nid(), "type": "row", "title": title, "collapsed": False, "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}

panels = []
y = 0
panels.append(row("Fleet at a glance", y)); y += 1
zero_good = thr((None, GREEN), (1, RED))
panels += [
    stat("Scrape targets down", 'count(up == 0) or vector(0)', 0, y, thresholds=zero_good,
         desc="Targets Prometheus cannot scrape. Scrape failing, not necessarily host down."),
    stat("Alerts firing", 'count(ALERTS{alertstate="firing"}) or vector(0)', 4, y, thresholds=zero_good),
    stat("Probes failing", 'count(probe_success == 0) or vector(0)', 8, y, thresholds=zero_good,
         desc="Blackbox HTTP / ICMP / DNS probes currently failing."),
    stat("UPS battery", 'max(network_ups_tools_battery_charge)', 12, y, unit="percent",
         thresholds=thr((None, RED), (30, ORANGE), (60, GREEN))),
    stat("UPS runtime", 'max(network_ups_tools_battery_runtime)', 16, y, unit="s",
         thresholds=thr((None, RED), (300, ORANGE), (900, GREEN))),
    stat("UPS power", 'max(network_ups_tools_ups_status{flag="OB"})', 20, y,
         thresholds=thr((None, GREEN), (1, RED)),
         mappings=[{"type": "value", "options": {"0": {"text": "On mains", "color": GREEN},
                                                 "1": {"text": "ON BATTERY", "color": RED}}}]),
]
y += 4

# ---- Host table ------------------------------------------------------------
panels.append(row("Hosts", y)); y += 1
mem = ('100 * (1 - max by (instance) (node_memory_MemAvailable_bytes) / max by (instance) (node_memory_MemTotal_bytes))'
       ' or 100 * (1 - (max by (instance) (node_memory_free_bytes) + max by (instance) (node_memory_inactive_bytes))'
       ' / max by (instance) (node_memory_size_bytes))')
host_targets = [
    tgt('max by (instance, nodename, sysname) (node_uname_info{job="node"})', "A", instant=True, fmt="table"),
    tgt('max by (instance) (up{job="node"})', "B", instant=True, fmt="table"),
    tgt('100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{job="node",mode="idle"}[5m])))', "C", instant=True, fmt="table"),
    tgt(mem, "D", instant=True, fmt="table"),
    tgt('100 * (1 - max by (instance) (node_filesystem_avail_bytes{job="node",mountpoint="/"}) / max by (instance) (node_filesystem_size_bytes{job="node",mountpoint="/"}))', "E", instant=True, fmt="table"),
    tgt('max by (instance) (node_load1{job="node"})', "F", instant=True, fmt="table"),
    tgt('max by (instance) (time() - node_boot_time_seconds{job="node"})', "G", instant=True, fmt="table"),
]
pct_gauge = lambda name: {"matcher": {"id": "byName", "options": name}, "properties": [
    {"id": "unit", "value": "percent"}, {"id": "decimals", "value": 0}, {"id": "min", "value": 0}, {"id": "max", "value": 100},
    {"id": "custom.cellOptions", "value": {"type": "gauge", "mode": "basic", "valueDisplayMode": "text"}},
    {"id": "thresholds", "value": thr((None, GREEN), (75, ORANGE), (90, RED))}, {"id": "color", "value": {"mode": "thresholds"}}]}
host_table = {
    "id": nid(), "type": "table", "title": "Hosts", "datasource": DS,
    "description": "One row per node_exporter target. Click a host for its Node Exporter Full dashboard.",
    "gridPos": {"x": 0, "y": y, "w": 24, "h": 13}, "targets": host_targets,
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
        {"matcher": {"id": "byName", "options": "Status"}, "properties": [
            {"id": "mappings", "value": [{"type": "value", "options": {
                "1": {"text": "UP", "color": GREEN}, "0": {"text": "DOWN", "color": RED}}}]},
            {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}},
            {"id": "custom.width", "value": 90}]},
        pct_gauge("CPU"), pct_gauge("Memory"), pct_gauge("Root disk"),
        {"matcher": {"id": "byName", "options": "Load 1m"}, "properties": [{"id": "decimals", "value": 2}]},
        {"matcher": {"id": "byName", "options": "Uptime"}, "properties": [{"id": "unit", "value": "dtdurations"}]},
    ]},
    "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}},
}
panels.append(host_table); y += 13

# ---- Probes ----------------------------------------------------------------
panels.append(row("Service probes", y)); y += 1
panels.append({
    "id": nid(), "type": "state-timeline", "title": "Blackbox probes (HTTP / ICMP / DNS)", "datasource": DS,
    "gridPos": {"x": 0, "y": y, "w": 24, "h": 9},
    "targets": [tgt('probe_success', "A", legend="{{instance}}")],
    "fieldConfig": {"defaults": {"color": {"mode": "thresholds"}, "thresholds": thr((None, RED), (1, GREEN)),
        "mappings": [{"type": "value", "options": {"0": {"text": "DOWN", "color": RED}, "1": {"text": "UP", "color": GREEN}}}],
        "custom": {"fillOpacity": 80, "lineWidth": 0}}, "overrides": []},
    "options": {"showValue": "never", "mergeValues": True, "rowHeight": 0.8, "alignValue": "left",
                "legend": {"showLegend": False}, "tooltip": {"mode": "single"}},
})
y += 9

# ---- Trends ------------------------------------------------------------------
panels.append(row("Trends", y)); y += 1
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
panels += [
    ts("CPU busy, top 6 hosts",
       'topk(6, 100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{job="node",mode="idle"}[$__rate_interval]))))',
       "{{instance}}", 0, 8, "percent", mx=100),
    ts("Memory used, top 6 hosts", "topk(6, " + mem + ")", "{{instance}}", 8, 8, "percent", mx=100),
    ts("OPNsense WAN throughput",
       [tgt('8 * rate(node_network_receive_bytes_total{instance="opnsense",device="vtnet1"}[$__rate_interval])', "A", legend="Download"),
        tgt('8 * rate(node_network_transmit_bytes_total{instance="opnsense",device="vtnet1"}[$__rate_interval])', "B", legend="Upload")],
       None, 16, 8, "bps", desc="vtnet1 = WAN on the OPNsense VM."),
]
y += 9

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
    "id": nid(), "type": "table", "title": "Guests on swearengen, wu and garrett", "datasource": DS,
    "gridPos": {"x": 0, "y": y, "w": 24, "h": 12}, "targets": pve_targets,
    "transformations": [
        {"id": "merge", "options": {}},
        {"id": "organize", "options": {
            "excludeByName": {"Time": True, "Value #A": True},
            "indexByName": {"instance": 0, "name": 1, "id": 2, "type": 3, "Value #B": 4, "Value #C": 5, "Value #D": 6, "Value #E": 7},
            "renameByName": {"instance": "Node", "name": "Guest", "id": "ID", "type": "Type", "Value #B": "State",
                             "Value #C": "CPU", "Value #D": "Memory", "Value #E": "Uptime"}}},
        {"id": "sortBy", "options": {"sort": [{"field": "Node"}]}},
    ],
    "fieldConfig": {"defaults": {"custom": {"align": "auto"}}, "overrides": [
        {"matcher": {"id": "byName", "options": "State"}, "properties": [
            {"id": "mappings", "value": [{"type": "value", "options": {
                "1": {"text": "running", "color": GREEN}, "0": {"text": "stopped", "color": "#8E8E8E"}}}]},
            {"id": "custom.cellOptions", "value": {"type": "color-text"}}, {"id": "custom.width", "value": 100}]},
        pct_gauge("CPU"), pct_gauge("Memory"),
        {"matcher": {"id": "byName", "options": "Uptime"}, "properties": [{"id": "unit", "value": "dtdurations"}]},
    ]},
    "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}},
})

dash = {"uid": "homelab-overview", "title": "Homelab Overview", "tags": ["homelab", "fleet"],
        "timezone": "browser", "refresh": "30s", "time": {"from": "now-6h", "to": "now"},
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
