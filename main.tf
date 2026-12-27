locals {
  # Must be installed on the Keycloak server: https://github.com/janus-iam/keycloak-theme
  theme = "janus"
}

module "realm_master_ro_account" {
  source = "./modules/realm_master_ro_account"

  realm_id = "master"
  username = var.realm_viewer_username
  password = var.realm_viewer_password
}

module "realms" {
  source = "./modules/realms"

  theme = local.theme
}

module "oidc_clients" {
  source   = "./modules/oidc_clients"
  for_each = module.realms.realm_ids

  realm_id          = each.value
  theme             = local.theme
  applications_file = "${path.module}/applications/${each.key}.yaml"
  # role_list is a SAML scope and cannot be assigned to these OIDC clients.
  default_scopes = [
    for scope in module.realms.default_client_scopes[each.key] : scope
    if scope != "role_list"
  ]
  default_optional_scopes = module.realms.optional_client_scopes[each.key]
}
