# The first REAL host on garrett - not a smoke test. Everything learned in
# the smoke-test phase is baked in from the start: unprivileged (avoids the
# root@pam-only feature-flag restriction), nesting enabled (avoids the
# ~25s systemd/D-Bus SSH login delay), SSH key injected at creation.

resource "proxmox_virtual_environment_container" "icinga2" {
  vm_id        = 302
  node_name    = var.garrett_node_name
  unprivileged = true

  initialization {
    hostname = "icinga2"

    user_account {
      keys = ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIBVEd/VW5X/fCP+eZ7b9623mexDR3zzn44G/EOmqK6P aba@dority"]
    }

    ip_config {
      ipv4 {
        address = "10.79.20.40/24" # adjust if you'd rather use a different host IP
        gateway = "10.79.20.1"     # confirm this matches OPNsense's real VLAN 20 gateway
      }
    }
  }

  network_interface {
    name    = "eth0"
    bridge  = "vmbr0" # confirmed working from the smoke test
    vlan_id = 20
  }

  features {
    nesting = true
  }

  operating_system {
    # Same template already downloaded to garrett during the smoke test.
    template_file_id = "local:vztmpl/debian-13-standard_13.6-1_amd64.tar.zst"
    type             = "debian"
  }

  cpu {
    cores = 2 # Icinga2 + IcingaWeb2 later will want more headroom than the 1-core smoke test
  }

  memory {
    dedicated = 1024
  }

  disk {
    datastore_id = "local-lvm"
    size         = 8 # more room than the smoke test for package installs, check plugins, logs
  }

  started = true
}

output "icinga2_ip" {
  value = "10.79.20.40"
}
