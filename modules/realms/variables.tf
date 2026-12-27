variable "app_realms" {
  description = "Application realms (prod/dev) with admin-managed hash and picture attributes."
  type = map(object({
    display_name      = string
    display_name_html = string
  }))
  default = {
    prod = {
      display_name      = "Canens"
      display_name_html = "<a href='https://getjanus.eu/governance/realms#realm-prod--canens'>Canens</a>"
    }
    dev = {
      display_name      = "Proca - dont try to use your credentials (this is a dev environnement)"
      display_name_html = "<a href='https://getjanus.eu/governance/realms#realm-dev--proca'>Proca - dont try to use your credentials (this is a dev environnement)</a>"
    }
  }
}

variable "ops_realm" {
  description = "Operations realm used to secure management apps via OIDC."
  type = object({
    realm             = string
    display_name      = string
    display_name_html = string
  })
  default = {
    realm             = "ops"
    display_name      = "Carna"
    display_name_html = "<a href='https://getjanus.eu/governance/realms#realm-ops--carna'>Carna</a>"
  }
}

variable "theme" {
  description = "Keycloak theme for the login, account, admin, and email pages of every realm. Must be installed on the server."
  type        = string
}
