# dority only. The endpoint is fixed here so that no variable can aim this
# configuration at another host. No ssh block: everything goes through the API.

provider "proxmox" {
  endpoint  = "https://10.79.10.20:8006/"
  api_token = var.dority_api_token

  # dority's CA is self-signed. Point SSL_CERT_FILE at it for these commands
  # only, so that merrick as a whole does not have to trust it.
  insecure = false
}
