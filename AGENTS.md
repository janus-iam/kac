# AGENTS.md

Guidance for AI agents working in **janus-kac** (Keycloak KaC via OpenTofu).

## Stack

- **CLI**: OpenTofu (`tofu`), never `terraform` for commands or docs in this repo
- **Provider**: `keycloak/keycloak` `>= 5.11.0`
- **HCL**: keep the language block as `terraform { ... }` (OpenTofu compatibility); do not rename it to `tofu {`
- **Env vars**: still `TF_VAR_*` (OpenTofu-compatible)

## Where code runs

| Stack | Path | Who runs it |
|-------|------|-------------|
| Bootstrap | `init/` | **Developer machine only** (admin password) |
| Day-2 | root `main.tf` + `modules/` | **CI only** (client `tofu` credentials) |

Do **not** add `init/` to GitHub Actions. Do **not** instruct developers to apply day-2 locally as the normal path.

## Layout

- `init/` — creates confidential Keycloak client `tofu` in `master` + admin role
- `modules/realms` — `prod` (canens), `dev` (proca), `ops` (carna)
- `modules/realm_master_ro_account` — read-only master user (`view-realm` only)
- `modules/oidc_clients` — public PKCE clients from YAML
- `applications/{prod,dev,ops}.yaml` — app definitions per realm

## Conventions

### OpenTofu / Keycloak

- Automation client id default: `tofu` (not `terraform`)
- OIDC app clients: `access_type = "PUBLIC"`, `pkce_code_challenge_method = "S256"`, `login_theme = "keycloak"`
- Prefer modules under `modules/`; wire them from root `main.tf`
- Prefer `for_each` over `count`
- No `outputs.tf` in this repo — do not reintroduce outputs unless asked
- Do not commit `*.tfstate`, `*.tfvars`, or secrets

### Realms

- **prod/dev**: user attributes `hash` and `picture` (admin-only edit); `picture` defaults to `1.jpg`, pattern `digits.jpg` with optional `?v=`; `hash` in default OIDC via profile/client mapper; `picture` via optional `picture` scope
- **ops**: management apps / Traefik OIDC; `ssl_required = "external"` hardcoded

### Applications YAML

```yaml
app-id:
  display_name: ...
  description: ...
  valid_redirect_uris:
    - https://...
  backchannel_logout_url: https://...  # optional
```

Keys = `client_id`. Loaded with `yamldecode(file(...))` and `for_each`. `backchannel_logout_url` is optional: when omitted, the client is left without a back-channel logout URL (Keycloak default).

## Commands

```bash
# Bootstrap (laptop)
cd init && tofu init && tofu apply -var-file=main.tfvars

# Validate
tofu fmt -recursive && tofu validate
cd init && tofu validate

# Day-2 local debug only (normally CI)
just apply-main <client-secret>
```

CI: `.github/workflows/keycloak.yml` — `tofu plan` on PR with read-only secrets, `tofu apply` on `main` with write secrets. Plan secrets: `KC_URL`, `KC_PLAN_CLIENT_ID`, `KC_PLAN_CLIENT_SECRET`, `R2_PLAN_ACCESS_KEY_ID`, `R2_PLAN_SECRET_ACCESS_KEY`. Apply secrets (GitHub Environment `apply`): `KC_APPLY_CLIENT_ID`, `KC_APPLY_CLIENT_SECRET`, `R2_APPLY_ACCESS_KEY_ID`, `R2_APPLY_SECRET_ACCESS_KEY`. Shared: `KC_REALM_VIEWER_USERNAME`, `KC_REALM_VIEWER_PASSWORD`, `TF_STATE_PASSPHRASE`. Required PR check: `tofu-plan`. A PR that changes `.github/workflows/keycloak.yml` skips the secret-bearing plan job and fails `tofu-plan`.

## Security

- Never put Keycloak admin password or `init/` state in CI
- Treat state as sensitive (`client_secret` is stored there)
- Rotate automation client secret if state leaked
- PR plan must use the read-only Keycloak client and R2 token; never give plan jobs the apply credentials
- `modules/realm_master_ro_account` password has no default; CI must pass `TF_VAR_realm_viewer_password`

## Style

Follow `.agents/skills/terraform-style-guide` for HCL style, but say **OpenTofu** / run **`tofu`** in user-facing text and scripts for this project.
