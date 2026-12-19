variable "realm_id" {
  description = "Realm that hosts the viewer user."
  type        = string
  default     = "master"
}

variable "username" {
  description = "Username for the read-only realm viewer account."
  type        = string
  default     = "realm-viewer"
}

variable "password" {
  description = "Password for the read-only realm viewer account. Required; no default."
  type        = string
  sensitive   = true
}

variable "email" {
  description = "Email for the read-only realm viewer account."
  type        = string
  default     = "no-reply@getjanus.eu"
}

variable "first_name" {
  description = "First name for the read-only realm viewer account."
  type        = string
  default     = "Realm"
}

variable "last_name" {
  description = "Last name for the read-only realm viewer account."
  type        = string
  default     = "Viewer"
}

variable "temporary_password" {
  description = "Whether the viewer must change password on first login."
  type        = bool
  default     = false
}
