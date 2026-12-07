# Shared dev-realm accounts. The password is the username.
locals {
  dev_users = toset([
    "alice",
    "bob",
    "carol",
    "dave",
    "eve",
    "frank",
    "grace",
    "heidi",
    "ivan",
    "judy",
    "test"
  ])
}

resource "keycloak_user" "dev" {
  for_each = local.dev_users

  realm_id = keycloak_realm.app["dev"].id
  username = each.value
  enabled  = true

  email          = "${each.value}@janus-test-users.com"
  email_verified = true

  attributes = {
    plain_email = "${each.value}@example.com"
    hash        = sha256(each.value)
    picture     = "https://api.dicebear.com/9.x/thumbs/svg?seed=${each.value}"
  }

  initial_password {
    value     = each.value
    temporary = false
  }

  depends_on = [keycloak_realm_user_profile.app]
}
