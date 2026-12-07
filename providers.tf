terraform {
  required_providers {
    keycloak = {
      source  = "keycloak/keycloak"
      version = ">= 5.11.0"
    }
  }
}

provider "keycloak" {
  url           = var.keycloak_url
  realm         = "master"
  client_id     = var.automation_client_id
  client_secret = var.automation_client_secret

  tls_insecure_skip_verify = true
}
