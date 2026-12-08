output "pve_version" {
  value = data.proxmox_version.pve.version
}

output "pve_nodes" {
  value = data.proxmox_virtual_environment_nodes.all.names
}
