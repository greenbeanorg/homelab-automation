# The test server for the timed wiki rebuild (WIKI-REBUILD-2026-12.md in
# homelab-docs). The ID, node, name and address are deliberately not variables.
#
# No prevent_destroy: the test destroys this VM at the end of each session.

resource "proxmox_virtual_environment_vm" "wiki_test" {
  vm_id     = 980
  name      = "wiki-test"
  node_name = "dority"

  # The API account's rights are on this pool. Rights set on /vms/980 would be
  # deleted by Proxmox along with the VM.
  pool_id = "wiki-test"

  on_boot = false

  # The image has not been checked for a guest agent, and waiting for a missing
  # one stalls Terraform. Without it, stop the VM rather than shut it down.
  stop_on_destroy = true
  agent {
    enabled = false
  }

  # Destroy this VM's own disks and nothing else: no search of the storages for
  # other volumes numbered 980, and no edits to backup or replication jobs.
  delete_unreferenced_disks_on_destroy = false
  purge_on_destroy                     = false

  cpu {
    cores = 2
    type  = "x86-64-v3" # RHEL 10 does not run on less
  }

  memory {
    dedicated = 6144
  }

  operating_system {
    type = "l26"
  }

  serial_device {}

  disk {
    datastore_id = "local-lvm"
    interface    = "scsi0"
    import_from  = "local:import/rhel-10.3-x86_64-kvm.qcow2" # copied to dority by hand
    size         = 40
    discard      = "on"
  }

  network_device {
    bridge  = "vmbr0"
    vlan_id = 20
  }

  initialization {
    datastore_id = "local-lvm"

    dns {
      servers = ["10.79.10.250", "10.79.10.249"]
    }

    ip_config {
      ipv4 {
        address = "10.79.20.114/24"
        gateway = "10.79.20.1"
      }
    }

    user_account {
      username = "aba"
      keys     = [var.ssh_public_key]
    }
  }
}
