# homelab-automation

[![CI](https://github.com/greenbeanorg/homelab-automation/actions/workflows/ci.yml/badge.svg)](https://github.com/greenbeanorg/homelab-automation/actions/workflows/ci.yml)

The code that runs my homelab: DNS, firewall policy, monitoring, patching,
backups and lab builds, across Proxmox, OPNsense, TrueNAS and a cloud host.

The reasoning, test results and failures are written up as runbooks in
[homelab-docs](https://github.com/greenbeanorg/homelab-docs). This repo is the
code behind them.

## Start here

| Project | Code | Write-up |
| --- | --- | --- |
| **Internal DNS:** PowerDNS primary, BIND secondary, signed transfers, records generated from the inventories | [`ansible/dns.yml`](ansible/dns.yml), [`dns/`](dns) | [AUTHORITATIVE-DNS](https://github.com/greenbeanorg/homelab-docs/blob/main/AUTHORITATIVE-DNS.md) |
| **DNS policy on the firewall:** an OPNsense API role that reads back what it wrote, tests with live traffic, and backs out on failure | [`ansible/roles/opnsense_dns_enforce/`](ansible/roles/opnsense_dns_enforce) | [DNS-ENFORCEMENT](https://github.com/greenbeanorg/homelab-docs/blob/main/DNS-ENFORCEMENT.md) |
| **Rolling patches:** a canary, growing batches, load-balancer drain, health checks | [`lab-fleet/patch.yml`](lab-fleet/patch.yml) | [ROLLING-PATCH-CANARY](https://github.com/greenbeanorg/homelab-docs/blob/main/ROLLING-PATCH-CANARY-2026-12.md) |
| **Ordered lab power up and down:** quorum and storage checks before any VM starts | [`lab-fleet/lab-up.yml`](lab-fleet/lab-up.yml), [`lab-down.yml`](lab-fleet/lab-down.yml) | [LAB-POWER-CYCLE](https://github.com/greenbeanorg/homelab-docs/blob/main/LAB-POWER-CYCLE-ANSIBLE-2026-12.md) |
| **Router host rebuild:** the script that copied, restored and checked the live router before a 6.5-minute cutover | [`router-host/`](router-host) | [ROUTER-HOST-REBUILD](https://github.com/greenbeanorg/homelab-docs/blob/main/ROUTER-HOST-REBUILD-2026-12.md) |
| **Monitoring:** Prometheus, Alertmanager and Grafana for 22 hosts, with unit-tested alert rules | [`monitoring/`](monitoring) | [MONITORING](https://github.com/greenbeanorg/homelab-docs/blob/main/MONITORING.md) |

## Everything else

| Folder | What it does |
| --- | --- |
| [`ansible/node-exporter/`](ansible/node-exporter) | Rolls node_exporter out to Linux and the BSDs. Its inventory also feeds DNS and the monitoring targets |
| [`ansible/pihole-lists.yml`](ansible/pihole-lists.yml) | Keeps the blocklists identical on both Pi-holes |
| [`ansible/netbox.yml`](ansible/netbox.yml), [`netbox/`](netbox) | NetBox in Docker on pinned images, reachable from the admin machines only. The network, machines, guests, cables and UPS power are loaded from three files, the inventories and the live Proxmox hosts, by a user that cannot delete anything. A daily check alerts when NetBox and reality differ |
| [`backup/`](backup) | Nightly backups of the DNS databases, of selected hosts (the wiki, the UPS server, NetBox), and of anything on the control node that isn't on GitHub |
| [`dashboards/`](dashboards) | Terminal dashboards for the UPS servers and both Pi-holes. One file each, no per-host settings |
| [`kea/`](kea) | A hot-standby Kea DHCP pair: configs, a deploy check and a scripted failover test |
| [`uptime-kuma/`](uptime-kuma) | Uptime Kuma monitors defined in YAML and synced by a script |
| [`terraform/wiki-rebuild/`](terraform/wiki-rebuild) | A throwaway VM for a timed rebuild of the wiki server, with its own state, provider and API account |
| [`terraform/`](terraform), [`ansible/site.yml`](ansible/site.yml), [`app/`](app), [`k8s/`](k8s) | The k3s demo below |

## How it fits together

One inventory describes the hosts. DNS records, monitoring targets and
node_exporter are all driven from it, so a new machine is described once.

```mermaid
flowchart LR
    inv["Ansible inventories"]
    inv -->|pdns-sync.py| dns["PowerDNS + BIND"]
    inv -->|gen-targets.py| prom["Prometheus targets"]
    inv -->|site.yml| ne["node_exporter<br/>on each host"]
    ne --> prom
    prom --> am["Alertmanager"] --> phone["Phone"]
    prom --> graf["Grafana"]
```

## The k3s demo

Terraform and Ansible build a small k3s cluster on one Proxmox host, run a
Flask + PostgreSQL task app on it, and publish it over TLS through nginx on a
cloud host connected by WireGuard. **The app is offline at the moment**, so its
host can be used for other labs.

```mermaid
flowchart TB
    user["Browser"] -->|HTTPS| nginx
    subgraph kk1["kk1 (Oracle Cloud)"]
        nginx["nginx + certbot"]
    end
    subgraph garrett["garrett (Proxmox)"]
        subgraph cluster["k3s cluster"]
            k3s1["k3s1<br/>server"]
            k3s2["k3s2<br/>agent"]
            k3s3["k3s3<br/>agent"]
        end
        pg[("postgres1")]
        icinga["icinga2"]
    end
    nginx -->|WireGuard| k3s1
    k3s1 --- k3s2
    k3s1 --- k3s3
    cluster -->|SQL| pg
    icinga -->|checks| pg
    icinga -->|HTTP check| k3s1
```

All three k3s nodes are LXCs on the same physical host, so this is a working
multi-node cluster, not real fault tolerance. There's no container registry
either; each node builds the image locally.

**Things I ran into**

- Proxmox API tokens are capped by the owning user's permissions under
  Privilege Separation
- Unprivileged LXCs need `nesting` enabled, or SSH logins hang for ~25 seconds
  waiting on systemd-logind
- Minimal LXC templates don't include `sudo`, which breaks Ansible
  `become_user` tasks
- A schema-level GRANT in PostgreSQL doesn't cover tables owned by another
  role; the fix was explicit per-table grants
- `hostalive` misreads this host's `ping` output; I switched to `check_icmp`
- Ansible re-templating the nginx config was wiping certbot's SSL changes; the
  template task is now skipped once a cert exists. My first commit of that fix
  replaced the whole task file with a copy of the `app-db` role by mistake, and
  I didn't catch it until December

## Checks

[GitHub Actions](.github/workflows/ci.yml) runs on every push and pull request:

| Job | What it checks |
| --- | --- |
| Ansible | Every playbook parses with only the collections in [`ansible/requirements.yml`](ansible/requirements.yml), then `ansible-lint` |
| Scripts and secrets | ShellCheck, Python errors, and the pre-commit secret scan over every file |
| Terraform | `fmt` and `validate` |
| Prometheus rules | Config and rule syntax, unit tests for the alerts, and that the target list still matches the inventories |

[`scripts/check.sh`](scripts/check.sh) runs most of the same checks before a commit.

It checks the code, not the lab: nothing in it can reach my hosts. Naming rules
are switched off in [`.ansible-lint`](.ansible-lint), and older findings are
listed per file in [`.ansible-lint-ignore`](.ansible-lint-ignore), so anything
new fails.

## Security

- Secrets live in gitignored files, never committed. Example files use
  placeholders, and a pre-commit hook blocks anything that looks like a secret
- `no_log` on tasks that handle passwords
- Read-only or narrowly scoped credentials: the Proxmox monitoring token can
  only read, and the backup SSH keys can only write to one directory
- Private addresses are published on purpose. Public addresses aren't

After cloning, install the hook:

```bash
cp scripts/pre-commit .git/hooks/pre-commit && chmod +x .git/hooks/pre-commit
```

## How this was built

I use Claude heavily as a pair-programming, debugging and writing assistant. It
drafts much of the code and the docs. I decide what to build, run it on my own
hosts, test it, break it on purpose, and commit it.

The rules Claude Code works under are in the repo: [`CLAUDE.md`](CLAUDE.md) for
guidance, and [`.claude/`](.claude) for what is enforced. It can't finish while
the checks fail, can't read secret files with its file tools, and leaves
anything that reaches a host to me.

The k3s layer worked, but I haven't done much with it since getting it running;
hands-on Kubernetes is what I'm learning now.
