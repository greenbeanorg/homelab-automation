# homelab-automation

Code that runs a live home network: DNS, firewall, monitoring, backups, labs.
This repo is public.

## Check your work

- `scripts/check.sh` runs what CI runs, as far as the local tools allow. A Stop
  hook runs it before you finish. SKIP means not tested: say so, never call it a pass.
- Passing means the code parses, not that it works. For anything that touches a
  host, also give the command that proves the outcome (`dig`, `curl`,
  `systemctl is-active`) and what good output looks like.

## Who does what

- You write code on a branch and run checks. Andy runs everything that reaches a
  host (`terraform plan` and `apply`, playbooks, ssh) and pushes.
- Give those commands exactly, with the host to run them on: read-only check
  first, then `--check --diff` or `terraform plan`, then the real run.
- Never state a host's current setup from memory or from an old doc. Ask for a
  read-only command's output first.

## Rules

- No secrets, tokens, MAC addresses, public IPs or ISP details in any tracked
  file. Private 10.79.x.x addresses are fine. Secrets come from gitignored
  `secrets.yml` and `terraform.tfvars`; update the `.example` file next to them.
- Don't use `--no-verify`, add to `.ansible-lint-ignore`, or weaken a check to
  get past it. Fix the cause or ask.
- Pin versions: images by version and digest, GitHub Actions by commit,
  collections in `ansible/requirements.yml`.
- Roles must report no changes on a second run. Use `no_log` on tasks that
  handle secrets.
- Runbooks live in the `homelab-docs` repo, not here. No git publishing steps
  inside a runbook.

## Things that look different from what they are

- `terraform/` is the k3s demo on garrett. It is offline but has real state.
  Never plan or apply it for other work: a new project gets its own directory,
  state, provider and committed lock file.
- `terraform/wiki-rebuild/` is one of those: the wiki rebuild test VM on dority.
  It shares nothing with the demo above it.
- `ansible/ansible.cfg` loads every file in `inventory/`. Name the hosts or group
  in each play, and never use `hosts: all` outside `lab-fleet/`.
- `ansible/node-exporter/inventory.yml` also feeds DNS and monitoring. After
  changing it, run `python3 monitoring/gen-targets.py`.
- `monitoring/prometheus/targets/` is generated. Don't edit it by hand.
- The `app/`, `k8s/` and `app-*` role code belongs to the offline demo. Don't
  copy its patterns.
