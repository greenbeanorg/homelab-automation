variable "dority_api_token" {
  description = "API token of terraform-wiki@pve on dority: 'terraform-wiki@pve!rebuild=<secret>'"
  type        = string
  sensitive   = true

  validation {
    condition     = startswith(var.dority_api_token, "terraform-wiki@pve!rebuild=")
    error_message = "This must be the terraform-wiki@pve!rebuild token made on dority."
  }
}

variable "ssh_public_key" {
  description = "Public key that may log in to the test VM as aba"
  type        = string

  validation {
    condition     = can(regex("^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp[0-9]+) [A-Za-z0-9+/=]+( [^\r\n]*)?$", var.ssh_public_key))
    error_message = "This must be one line holding an SSH public key."
  }
}
