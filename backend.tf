terraform {
  backend "s3" {
    bucket    = "janus-state-encrypted"
    key       = "caas/day2/terraform.tfstate"
    region    = "auto"
    endpoints = { s3 = "https://d611b67b13567053d43ae6ae2c0a736b.eu.r2.cloudflarestorage.com" }

    encrypt                     = true
    use_lockfile                = true
    use_path_style              = true
    skip_credentials_validation = true
    skip_metadata_api_check     = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_s3_checksum            = true
  }

  encryption {
    key_provider "pbkdf2" "main" {
      passphrase = var.state_encryption_passphrase
    }

    method "aes_gcm" "main" {
      keys = key_provider.pbkdf2.main
    }

    state {
      method = method.aes_gcm.main
    }

    plan {
      method = method.aes_gcm.main
    }
  }
}
