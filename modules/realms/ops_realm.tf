# Ops realm for management apps that speak OIDC
# (for example Traefik via https://github.com/sevensolutions/traefik-oidc-auth).
resource "keycloak_realm" "ops" {
  realm             = var.ops_realm.realm
  display_name      = var.ops_realm.display_name
  display_name_html = var.ops_realm.display_name_html
  enabled           = true
  ssl_required      = "external"

  login_with_email_allowed = true
  reset_password_allowed   = true
  edit_username_allowed    = false

  login_theme   = var.theme
  account_theme = var.theme
  admin_theme   = var.theme
  email_theme   = var.theme

  internationalization {
    supported_locales = ["en"]
    default_locale    = "en"
  }
}

