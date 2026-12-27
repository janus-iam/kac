variable "realm_id" {
  description = "Keycloak realm ID where the OIDC clients are created."
  type        = string
}

variable "applications_file" {
  description = "Path to the YAML file describing OIDC applications for this realm."
  type        = string
}

variable "default_scopes" {
  description = "Default scopes assigned to every client in this realm."
  type        = list(string)
}

variable "default_optional_scopes" {
  description = "Optional scopes assigned to every client in this realm. plain_email, phone, and address are not included."
  type        = list(string)
}

variable "theme" {
  description = "Keycloak login theme for every client in this realm. Must be installed on the server."
  type        = string
}
