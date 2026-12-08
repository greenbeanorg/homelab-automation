variable "pve_endpoint" {
  description = "Proxmox API URL"
  type        = string
}

variable "pve_api_token" {
  description = "user@realm!tokenid=secret, supplied via TF_VAR_pve_api_token"
  type        = string
  sensitive   = true
}

variable "pve_node" {
  description = "Node name exactly as Proxmox reports it"
  type        = string
}

variable "pve_ssh_address" {
  description = "Address bpg uses for SSH operations on the node"
  type        = string
}
