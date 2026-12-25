# monitoring

Prometheus + Alertmanager + Grafana for the home site, running in Docker Compose on
`adams` (10.79.20.112, VLAN 20). Design, alerts and lessons learned are in
[MONITORING.md](https://github.com/greenbeanorg/homelab-docs/blob/main/MONITORING.md).

| Component | Port | Purpose |
|---|---|---|
| Prometheus | 9090 | Scrapes and stores metrics, evaluates alert rules |
| Alertmanager | 9093 | Groups/dedupes/inhibits alerts, routes to ntfy |
| alertmanager-ntfy | (internal) | Webhook → ntfy bridge |
| Grafana | 3000 | Dashboards |
| blackbox_exporter | 9115 | HTTP / ICMP / DNS probes |
| pve-exporter | 9221 | Proxmox API metrics (per guest) |
| nut_exporter | 9199 | UPS metrics from pi2b and odroidc5 |

## Prerequisites

### Firewall (OPNsense)
SERVERS → MGMT, source `10.79.20.112`, TCP 9100 (node_exporter on Proxmox hosts,
OPNsense, utter), TCP 8006 (Proxmox API) and TCP 3493 (NUT on odroidc5).

### Proxmox API token (on each of swearengen, wu, dority, garrett — unclustered)
```bash
pveum user add prometheus@pve
pveum acl modify / -user prometheus@pve -role PVEAuditor
pveum user token add prometheus@pve monitoring --privsep 0
```
Put each token value in `pve.yml` under that host's module.

### node_exporter on targets
| OS | Install |
|---|---|
| Debian / PVE / Raspberry Pi OS | `apt install prometheus-node-exporter` |
| Fedora | `dnf install node-exporter` (package name may vary — `dnf search node-exporter`) |
| FreeBSD | `pkg install node_exporter && sysrc node_exporter_enable=YES && sysrc node_exporter_listen_address=":9100" && service node_exporter start` |
| OpenBSD (utter) | `pkg_add node_exporter && rcctl enable node_exporter && rcctl start node_exporter` (fewer collectors than Linux; CPU, memory, filesystem and network are there) |
| OPNsense | System → Firmware → Plugins → `os-node_exporter`, enable, listen on LAN/MGMT |

### NUT
`upsd` on pi2b and odroidc5 must listen on its LAN address (it already does if the
secondaries connect). Confirm the UPS name with `upsc -l` and match it in `prometheus.yml`.

## Bring-up
```bash
cp .env.example .env                                  # set Grafana admin password
cp pve.yml.example pve.yml                            # add tokens
cp alertmanager-ntfy/auth.yml.example alertmanager-ntfy/auth.yml
# set the ntfy topic in alertmanager-ntfy/config.yml
docker compose up -d
```

## Verify
- http://10.79.20.112:9090/targets — everything UP (or a known reason why not)
- http://10.79.20.112:9090/alerts — rules loaded
- `curl -s 'http://10.79.20.112:9115/probe?module=dns_local&target=10.79.10.250' | grep probe_success`
- Test the alert path end to end: stop node_exporter on a lab box, wait ~5 min, get the ntfy push, start it again, get the resolved push.

## Config checks
```bash
docker compose exec prometheus promtool check config /etc/prometheus/prometheus.yml
docker compose exec prometheus promtool check rules /etc/prometheus/rules/homelab.yml
docker compose exec alertmanager amtool check-config /etc/alertmanager/alertmanager.yml
curl -X POST http://10.79.20.112:9090/-/reload       # apply prometheus.yml changes
```

## Updating an image
Every image is pinned as `name:version@sha256:digest`. The digest decides what runs; the
version is there for people.

1. Read the release notes, then get the digest of the new tag:
   `docker pull <name>:<version>` prints it.
2. Change both parts in `docker-compose.yml`. For Prometheus, also change
   `PROMETHEUS_VERSION` and `PROMETHEUS_SHA256` in `.github/workflows/ci.yml`. CI fails if
   the versions differ.
3. Merge, then on `adams`: `git pull && docker compose up -d`.

Back up Grafana first. An upgrade changes its database, so going back needs the old copy:

```bash
docker compose stop grafana
docker cp grafana:/var/lib/grafana - | gzip > ~/grafana-$(date +%F).tgz
```

## Grafana dashboards (import by ID)
- 1860 — Node Exporter Full
- Search grafana.com/dashboards for "Proxmox via Prometheus", "Blackbox Exporter", and "NUT"
