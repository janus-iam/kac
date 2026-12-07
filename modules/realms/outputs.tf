output "realm_ids" {
  description = "Keycloak realm ids keyed by logical name (prod, dev, ops)."
  # Use .realm (known at plan) so for_each works; still depends on the realm resources.
  value = merge(
    { for name, realm in keycloak_realm.app : name => realm.realm },
    { (keycloak_realm.ops.realm) = keycloak_realm.ops.realm },
  )
}

output "default_client_scopes" {
  description = "Realm default client scopes keyed by realm id."
  value = {
    for name, scope in keycloak_client_scope_assignments.realm :
    name => sort(scope.default_scopes)
  }
}

output "optional_client_scopes" {
  description = "Realm optional client scopes keyed by realm id. This is the baseline every OIDC client in that realm receives."
  value = {
    for name, scope in keycloak_client_scope_assignments.realm :
    name => sort(scope.optional_scopes)
  }
}
