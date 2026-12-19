locals {
  applications = yamldecode(file(var.applications_file))

  # Realm defaults, plus any scopes named on that client. The resource
  # replaces the client's whole optional set, so unlisted scopes are removed.
  application_optional_scopes = {
    for client_id, app in local.applications :
    client_id => sort(setunion(
      var.default_optional_scopes,
      coalesce(try(app.optional_scopes, null), []),
    ))
  }
}

resource "keycloak_openid_client" "app" {
  for_each = local.applications

  realm_id    = var.realm_id
  client_id   = each.key
  name        = each.value.display_name
  description = each.value.description
  enabled     = true

  access_type                  = "PUBLIC"
  login_theme                  = "keycloak"
  standard_flow_enabled        = true
  implicit_flow_enabled        = false
  direct_access_grants_enabled = false
  service_accounts_enabled     = false

  pkce_code_challenge_method = "S256"

  consent_required          = true
  display_on_consent_screen = true
  consent_screen_text       = "${each.value.display_name} also requires the following privileges :"

  base_url            = each.value.homepage_url
  valid_redirect_uris = each.value.valid_redirect_uris
  web_origins         = ["+"]

  # Omit when unset so Keycloak keeps the default: no back-channel logout.
  backchannel_logout_url = try(each.value.backchannel_logout_url, null)
}

resource "keycloak_client_scope_assignments" "app" {
  for_each = local.applications

  realm_id  = var.realm_id
  client_id = keycloak_openid_client.app[each.key].id

  default_scopes  = var.default_scopes
  optional_scopes = local.application_optional_scopes[each.key]
}

# Always emit the admin-managed hash claim for these clients.
resource "keycloak_openid_user_attribute_protocol_mapper" "hash" {
  for_each = local.applications

  realm_id  = var.realm_id
  client_id = keycloak_openid_client.app[each.key].id
  name      = "hash"

  user_attribute = "hash"
  claim_name     = "hash"

  add_to_id_token     = true
  add_to_access_token = true
  add_to_userinfo     = true
}
