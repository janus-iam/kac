provider "keycloak" {
  url       = var.keycloak_url
  realm     = "master"
  client_id = "admin-cli"
  username  = var.keycloak_username
  password  = var.keycloak_password

  tls_insecure_skip_verify = true
}
