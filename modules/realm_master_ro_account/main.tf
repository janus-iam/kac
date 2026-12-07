data "keycloak_openid_client" "master_realm" {
  realm_id  = var.realm_id
  client_id = "master-realm"
}

data "keycloak_role" "view_realm" {
  realm_id  = var.realm_id
  client_id = data.keycloak_openid_client.master_realm.id
  name      = "view-realm"
}

resource "keycloak_user" "viewer" {
  realm_id = var.realm_id
  username = var.username
  enabled  = true

  email      = var.email
  first_name = var.first_name
  last_name  = var.last_name

  initial_password {
    value     = var.password
    temporary = var.temporary_password
  }
}

# Exhaustive: strip any other role so this account stays read-only.
resource "keycloak_user_roles" "viewer" {
  realm_id   = var.realm_id
  user_id    = keycloak_user.viewer.id
  exhaustive = true

  role_ids = [
    data.keycloak_role.view_realm.id,
  ]
}
