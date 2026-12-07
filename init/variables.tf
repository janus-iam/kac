variable "keycloak_url" {
  description = "Base URL of Keycloak (for example: https://auth.example.com)."
  type        = string
}

variable "keycloak_username" {
  description = "Admin username in the master realm used to bootstrap the automation client."
  type        = string
  sensitive   = true
}

variable "keycloak_password" {
  description = "Admin password in the master realm used to bootstrap the automation client."
  type        = string
  sensitive   = true
}

variable "realm_id" {
  description = "Realm where the automation client is created."
  type        = string
  sensitive   = true
}

variable "client_id" {
  description = "Client ID for the OpenTofu automation confidential client."
  type        = string
  sensitive   = true
}

variable "client_name" {
  description = "Display name of the automation client in the Keycloak admin console."
  type        = string
  sensitive   = true
}

variable "client_secret" {
  description = "Optional fixed client secret. If null, Keycloak generates one."
  type        = string
  default     = null
  sensitive   = true
}

variable "assign_admin_role" {
  description = "Whether to assign the master realm admin role to the service account."
  type        = bool
  default     = true
}
