output "client_secret" {
  description = "Client secret for the Terraform automation client."
  value       = keycloak_openid_client.automation.client_secret
  sensitive   = true
}
