# Second real host on garrett. Same baseline as icinga2.tf: unprivileged,
# nesting enabled (fast SSH logins, learned the hard way in Stage 1).

resource "proxmox_virtual_environment_container" "postgres1" {
  vm_id        = 303
  node_name    = var.garrett_node_name
  unprivileged = true

  initialization {
    hostname = "postgres1"

    user_account {
      keys = ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIBVEd/VW5X/fCP+eZ7b9623mexDR3zzn44G/EOmqK6P aba@dority"]
    }

    ip_config {
      ipv4 {
        address = "10.79.20.50/24" # confirmed free against the current DNS list
        gateway = "10.79.20.1"
      }
    }
  }

  network_interface {
    name    = "eth0"
    bridge  = "vmbr0"
    vlan_id = 20
  }

  features {
    nesting = true
  }

  operating_system {
    template_file_id = "local:vztmpl/debian-13-standard_13.6-1_amd64.tar.zst"
    type             = "debian"
  }

  cpu {
    cores = 2
  }

  memory {
    dedicated = 2048 # Postgres wants more headroom than Icinga2's 1024
  }

  disk {
    datastore_id = "local-lvm"
    size         = 16 # room for actual data + WAL, not just the OS
  }

  started = true
}

output "postgres1_ip" {
  value = "10.79.20.50"
}
