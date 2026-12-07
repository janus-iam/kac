locals {
  realm_ids = merge(
    { for name, realm in keycloak_realm.app : name => realm.id },
    { (keycloak_realm.ops.realm) = keycloak_realm.ops.id },
  )

  # Scopes Keycloak already marks as realm defaults. role_list is the SAML scope.
  builtin_default_client_scopes = [
    "acr",
    "basic",
    "email",
    "profile",
    "role_list",
    "roles",
    "web-origins",
  ]

  # Copied onto new clients. plain_email, phone, and address stay off this list
  # and are granted per client from applications/<realm>.yaml.
  realm_optional_client_scopes = merge(
    {
      for name in keys(var.app_realms) :
      name => [
        "offline_access",
        "microprofile-jwt",
        keycloak_openid_client_scope.picture[name].name,
      ]
    },
    {
      (keycloak_realm.ops.realm) = [
        "offline_access",
        "microprofile-jwt",
      ]
    },
  )
}

# Built-in email scope uses ${emailScopeConsentText}; override that message.
resource "keycloak_realm_localization" "en" {
  for_each = local.realm_ids

  realm_id = each.value
  locale   = "en"
  texts = {
    emailScopeConsentText = "Proxied email address"
  }
}

resource "keycloak_openid_client_scope" "username" {
  for_each = local.realm_ids

  realm_id                            = each.value
  name                                = "username"
  description                         = "Includes the username claim"
  consent_screen_text                 = "Username"
  include_in_token_scope              = true
  include_in_openid_provider_metadata = true
}

resource "keycloak_openid_user_property_protocol_mapper" "username" {
  for_each = local.realm_ids

  realm_id        = each.value
  client_scope_id = keycloak_openid_client_scope.username[each.key].id
  name            = "username"

  user_property = "username"
  claim_name    = "username"

  add_to_id_token     = true
  add_to_access_token = true
  add_to_userinfo     = true
}

# Authoritative default + optional assignments for each realm. New clients
# inherit these; existing clients are managed separately in oidc_clients.
resource "keycloak_client_scope_assignments" "realm" {
  for_each = local.realm_ids

  realm_id = each.value

  default_scopes = concat(local.builtin_default_client_scopes, [
    keycloak_openid_client_scope.username[each.key].name,
  ])
  optional_scopes = local.realm_optional_client_scopes[each.key]
}
