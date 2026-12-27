resource "keycloak_realm" "app" {
  for_each = var.app_realms

  realm             = each.key
  display_name      = each.value.display_name
  display_name_html = each.value.display_name_html
  enabled           = true
  ssl_required      = "external"

  remember_me                          = true
  sso_session_idle_timeout_remember_me = "14d"
  sso_session_max_lifespan_remember_me = "30d"

  login_theme   = var.theme
  account_theme = var.theme
  admin_theme   = var.theme
  email_theme   = var.theme

  internationalization {
    supported_locales = ["en"]
    default_locale    = "en"
  }
}

# Full user profile is replaced by this resource — keep built-in attributes.
resource "keycloak_realm_user_profile" "app" {
  for_each = var.app_realms

  realm_id                   = keycloak_realm.app[each.key].id
  unmanaged_attribute_policy = "DISABLED"

  attribute {
    name = "username"

    permissions {
      view = ["admin", "user"]
      edit = ["admin"]
    }

    validator {
      name = "length"
      config = {
        min = "3"
        max = "255"
      }
    }

    validator {
      name = "username-prohibited-characters"
    }

    validator {
      name = "up-username-not-idn-homograph"
    }
  }

  attribute {
    name = "email"

    permissions {
      view = ["admin", "user"]
      edit = ["admin"]
    }

    validator {
      name = "email"
    }

    validator {
      name = "length"
      config = {
        max = "255"
      }
    }
  }

  # Real mailbox. `email` will a proxyfied address.
  attribute {
    name         = "plain_email"
    display_name = "Real email"

    permissions {
      view = ["admin", "user"]
      edit = ["admin"]
    }

    validator {
      name = "email"
    }

    validator {
      name = "length"
      config = {
        max = "255"
      }
    }
  }

  attribute {
    name         = "firstName"
    display_name = "$${firstName}"

    permissions {
      view = ["admin", "user"]
      edit = ["admin", "user"]
    }

    validator {
      name = "length"
      config = {
        max = "255"
      }
    }

    validator {
      name = "person-name-prohibited-characters"
    }
  }

  attribute {
    name         = "lastName"
    display_name = "$${lastName}"

    permissions {
      view = ["admin", "user"]
      edit = ["admin", "user"]
    }

    validator {
      name = "length"
      config = {
        max = "255"
      }
    }

    validator {
      name = "person-name-prohibited-characters"
    }
  }

  attribute {
    name          = "hash"
    display_name  = "Hash"
    default_value = "pistache"

    permissions {
      view = ["admin"]
      edit = ["admin"]
    }
  }

  attribute {
    name          = "picture"
    display_name  = "Picture"
    default_value = "1.jpg"

    permissions {
      view = ["admin"]
      edit = ["admin"]
    }

    validator {
      name = "pattern"
      config = {
        pattern = "^[0-9]+[.]jpg([?]v=[0-9]+)?$"
      }
    }
  }
}

data "keycloak_openid_client_scope" "profile" {
  for_each = var.app_realms

  realm_id = keycloak_realm.app[each.key].id
  name     = "profile"
}

# hash claim is always present via the default profile scope.
resource "keycloak_openid_user_attribute_protocol_mapper" "hash" {
  for_each = var.app_realms

  realm_id        = keycloak_realm.app[each.key].id
  client_scope_id = data.keycloak_openid_client_scope.profile[each.key].id
  name            = "hash"

  user_attribute = "hash"
  claim_name     = "hash"

  add_to_id_token     = true
  add_to_access_token = true
  add_to_userinfo     = true
}

resource "keycloak_openid_client_scope" "plain_email" {
  for_each = var.app_realms

  realm_id                            = keycloak_realm.app[each.key].id
  name                                = "plain_email"
  description                         = "Includes the user's real email claim when requested"
  consent_screen_text                 = "Real email address"
  include_in_token_scope              = true
  include_in_openid_provider_metadata = true
}

resource "keycloak_openid_user_attribute_protocol_mapper" "plain_email" {
  for_each = var.app_realms

  realm_id        = keycloak_realm.app[each.key].id
  client_scope_id = keycloak_openid_client_scope.plain_email[each.key].id
  name            = "plain_email"

  user_attribute = "plain_email"
  claim_name     = "plain_email"

  add_to_id_token     = true
  add_to_access_token = true
  add_to_userinfo     = true
}

resource "keycloak_openid_client_scope" "picture" {
  for_each = var.app_realms

  realm_id                            = keycloak_realm.app[each.key].id
  name                                = "picture"
  description                         = "Includes the user picture claim when requested"
  consent_screen_text                 = "Profile picture"
  include_in_token_scope              = true
  include_in_openid_provider_metadata = true
}

resource "keycloak_openid_user_attribute_protocol_mapper" "picture" {
  for_each = var.app_realms

  realm_id        = keycloak_realm.app[each.key].id
  client_scope_id = keycloak_openid_client_scope.picture[each.key].id
  name            = "picture"

  user_attribute = "picture"
  claim_name     = "picture"

  add_to_id_token     = true
  add_to_access_token = true
  add_to_userinfo     = true
}

