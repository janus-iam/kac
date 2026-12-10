resource "keycloak_openid_client" "automation" {
  realm_id  = var.realm_id
  client_id = var.client_id
  name      = var.client_name
  enabled   = true

  access_type                  = "CONFIDENTIAL"
  service_accounts_enabled     = true
  standard_flow_enabled        = false
  implicit_flow_enabled        = false
  direct_access_grants_enabled = false

  # Full Scope Allowed is deprecated (Keycloak 26.8+). Roles in tokens are the
  # intersection of service-account grants and this client's role scope mappings.
  full_scope_allowed = false

  client_secret = var.client_secret
}

# Keycloak 26.8+ rejects Admin API tokens that do not carry the kc-admin-api
# audience. The provider does not request optional scopes at login, so this
# must be a default scope. The list also keeps the scopes Keycloak assigns to
# a new service-account client; this resource replaces the full set.
resource "keycloak_client_scope_assignments" "automation" {
  realm_id  = var.realm_id
  client_id = keycloak_openid_client.automation.id

  default_scopes = [
    "acr",
    "basic",
    "email",
    "kc-admin-api",
    "profile",
    "roles",
    "service_account",
    "web-origins",
  ]
  optional_scopes = []
}

data "keycloak_role" "admin" {
  count = var.assign_admin_role ? 1 : 0

  realm_id = var.realm_id
  name     = "admin"
}

resource "keycloak_openid_client_service_account_realm_role" "admin" {
  count = var.assign_admin_role ? 1 : 0

  realm_id                = var.realm_id
  service_account_user_id = keycloak_openid_client.automation.service_account_user_id
  role                    = data.keycloak_role.admin[0].name
}

# Allow admin into the access token once Full Scope Allowed is off.
resource "keycloak_generic_role_mapper" "admin_scope" {
  count = var.assign_admin_role ? 1 : 0

  realm_id  = var.realm_id
  client_id = keycloak_openid_client.automation.id
  role_id   = data.keycloak_role.admin[0].id
}
