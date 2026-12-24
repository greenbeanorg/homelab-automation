#!/usr/bin/env bash
# Copy a live OPNsense VM to a replacement Proxmox install, restore it, apply the
# host's real network settings, and check the result.
#
#   bash router-host-refresh.sh           copy, restore, check. Leaves the new host running.
#   bash router-host-refresh.sh --final   the same, then shuts the new host down for the swap.
#
# Written for one job: rebuilding `wu` on 2026-12-24, with the replacement drive
# installed inside a VM on another host. Read this before reusing it:
# https://github.com/greenbeanorg/homelab-docs/blob/main/ROUTER-HOST-REBUILD-2026-12.md
#
# Run it from the control node. The live router is only read from. Safe to run again.
# Needs, on the new host, a copy of the old host's /etc in /root/old-wu/etc. That copy
# holds password hashes and private keys: delete it after the cutover.
#
# This differs from the copy that was used on the day in one way: it reads the network
# cards' settings from the live VM instead of having the WAN MAC written in here.
set -euo pipefail

OLD=root@10.79.10.10      # the live router's host
NEW=root@10.79.10.99      # the replacement, on a temporary address
BUILD=root@10.79.10.20    # the host running the build VM
BUILD_VM=995
FINAL=no
case "${1:-}" in
  "") ;;
  --final) FINAL=yes ;;
  *) echo "Usage: bash router-host-refresh.sh [--final]"; exit 2 ;;
esac
stop() { echo; echo "*** STOP: $* ***"; exit 1; }

echo "== 1/4 Checking both machines"
ssh "$OLD" 'ip -4 -br addr | grep -q "10\.79\.10\.10/" && qm status 100 | grep -q running' \
  || stop "the old host isn't at 10.79.10.10 with OPNsense running. Nothing changed."
ssh "$NEW" 'ip -4 -br addr | grep -q "10\.79\.10\.99/" && [ -s /root/old-wu/etc/network/interfaces ]' \
  || stop "the new host isn't answering at 10.79.10.99. Nothing changed."
if ssh "$NEW" 'qm status 100 2>/dev/null | grep -q running'; then
  stop "OPNsense is running on the NEW host. Nothing changed."
fi
LIVE_NETS=$(ssh "$OLD" 'qm config 100' | grep -E '^net[01]: ') || stop "couldn't read the live VM's network cards. Nothing changed."
[ "$(wc -l <<<"$LIVE_NETS")" -eq 2 ] || stop "expected two network cards on the live VM. Nothing changed."

echo "== 2/4 Copying OPNsense (about 6 minutes, internet stays up)"
F=/var/lib/vz/dump/vzdump-qemu-100-$(date +%Y_%m_%d-%H_%M_%S).vma.zst
ssh "$OLD" 'vzdump 100 --mode snapshot --compress zstd --stdout' \
  | ssh "$NEW" "cat > $F && zstd -tq $F && ls -lh $F" \
  || stop "the copy failed. The previous copy on the new host is untouched."
echo "COPY OK"

echo "== 3/4 Restoring it and setting the host's real network settings"
ssh "$NEW" "F=$F bash -s" <<'EOF' || stop "the restore failed. Don't swap the drive. Run this script again."
set -euo pipefail
O=/root/old-wu/etc
qmrestore "$F" 100 --storage local-lvm --force 1 | tail -2
qm set 100 --delete ide2
qm set 100 --boot order=scsi0
install -m 644 $O/network/interfaces /etc/network/interfaces
sed -i 's/10\.79\.10\.99/10.79.10.10/g' /etc/hosts
for k in $O/ssh/ssh_host_*_key; do
  install -m 600 $k /etc/ssh/
  install -m 644 $k.pub /etc/ssh/
done
sync
EOF

echo "== 4/4 Checking the result"
OLDKEY=$(ssh "$OLD" 'cat /etc/ssh/ssh_host_ed25519_key.pub' | awk '{print $2}')
ssh "$NEW" "OLDKEY=$OLDKEY LIVE_NETS=$(base64 -w0 <<<"$LIVE_NETS") bash -s" <<'EOF' || stop "a check failed. Don't swap the drive."
bad=0
t() { local name=$1; shift; if "$@" >/dev/null 2>&1; then echo "  PASS  $name"; else echo "  FAIL  $name"; bad=1; fi; }
C=$(qm config 100)
LIVE=$(base64 -d <<<"$LIVE_NETS")
has()  { grep -qE "$1" <<<"$C"; }
hasnt(){ ! grep -qE "$1" <<<"$C"; }
same() { [ "$(grep "^$1: " <<<"$C")" = "$(grep "^$1: " <<<"$LIVE")" ]; }
stopped() { qm status 100 | grep -q stopped; }
net()  { diff -q /root/old-wu/etc/network/interfaces /etc/network/interfaces; }
hosts(){ grep -q '10\.79\.10\.10[[:space:]]' /etc/hosts && ! grep -q '10\.79\.10\.99' /etc/hosts; }
key()  { [ "$(awk '{print $2}' /etc/ssh/ssh_host_ed25519_key.pub)" = "$OLDKEY" ]; }
boot() { find /boot/efi/EFI/BOOT -iname bootx64.efi | grep -q .; }
t "OPNsense copy is stopped"             stopped
t "OPNsense starts at boot"              has '^onboot: 1$'
t "8 GB of memory"                       has '^memory: 8192$'
t "disk is attached"                     has '^scsi0: local-lvm:vm-100-disk'
t "old installer ISO is gone"            hasnt '^ide2:'
t "virtual cables are plugged in"        hasnt 'link_down=1'
t "LAN card identical to the live VM"    same net0
t "WAN card identical to the live VM"    same net1
t "the host's real network config"       net
t "/etc/hosts has the real address"      hosts
t "SSH host key matches the old host"    key
t "UEFI fallback boot file"              boot
exit $bad
EOF

if [ "$FINAL" = yes ]; then
  echo "== Shutting down the new host (VM $BUILD_VM)"
  ssh "$BUILD" "qm shutdown $BUILD_VM --timeout 180; qm status $BUILD_VM | grep -q stopped" \
    || stop "VM $BUILD_VM is still running. Don't power off its host yet."
  echo; echo "*** READY TO SWAP ***"
else
  echo; echo "*** ALL GOOD. New host left running. For the cutover, run it again with --final ***"
fi
