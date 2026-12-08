provider "proxmox" {
  endpoint  = var.pve_endpoint
  api_token = var.pve_api_token
  insecure  = true # PVE's self-signed cert; revisit in the TLS lesson

  ssh {
    agent    = true
    username = "root"

    node {
      name    = var.pve_node
      address = var.pve_ssh_address
    }
  }
}
