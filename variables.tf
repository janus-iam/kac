variable "keycloak_url" {
  description = "Base URL of Keycloak (for example: https://auth.example.com)."
  type        = string
}

variable "automation_client_id" {
  description = "Client ID used by OpenTofu automation in the master realm."
  type        = string
}

variable "automation_client_secret" {
  description = "Client secret for the OpenTofu automation client."
  type        = string
  sensitive   = true
}

variable "realm_viewer_username" {
  description = "Username for the read-only master realm viewer account."
  type        = string
}

variable "realm_viewer_password" {
  description = "Password for the read-only master realm viewer account."
  type        = string
  sensitive   = true
}

variable "state_encryption_passphrase" {
  description = "Passphrase for OpenTofu client-side state/plan encryption."
  type        = string
  sensitive   = true
}
