# Janus Keycloak as Code

OpenTofu configuration that provisions [Keycloak](https://www.keycloak.org/) as IAM-as-a-Service for Janus: realms, a read-only master viewer, and public PKCE OIDC clients.

Provider: [`keycloak/keycloak`](https://registry.opentofu.org/providers/keycloak/keycloak) `>= 5.11.0`.

## Layout

| Path | Role | Where it runs |
|------|------|----------------|
| `init/` | Bootstrap: confidential `tofu` client in `master` (admin password) | **Dev machine only** |
| `main.tf` (day-2) | Realms, RO master account, OIDC clients | **CI only** |
| `modules/realms` | Realms `prod` (canens), `dev` (proca), `ops` (carna) | via day-2 |
| `modules/realm_master_ro_account` | Read-only `master` user (`view-realm` only) | via day-2 |
| `modules/oidc_clients` | Public PKCE clients from YAML, with `hash` claim mapper | via day-2 |
| `applications/{prod,dev,ops}.yaml` | Per-realm OIDC app definitions | via day-2 |

**Split of responsibility**

- `init/` is applied **only on a developer computer**. It needs the Keycloak admin password and must not run in GitHub Actions. The admin account can then be changed.
- Day-2 (`main.tf` and modules) is applied **only by CI**. Developers change code / YAML and open a PR; CI plans, then applies on `main`.

## Realms

| Realm ID | Display name | Purpose |
|----------|--------------|---------|
| `prod` | canens | App users — attributes `hash`, `picture`, and `plain_email` |
| `dev` | proca | Same as prod for non-prod |
| `ops` | carna | Management apps via OIDC (e.g. Traefik OIDC auth) |

On **prod** / **dev**:

- `hash` — admin-only; included by default via the `profile` scope and on each OIDC client
- `picture` — admin-only, defaults to `1.jpg`, pattern `digits.jpg` with optional `?v=`; available when the optional `picture` scope is requested
- `plain_email`, `phone`, and `address` — optional scopes granted only to clients that list them under `optional_scopes`

## Bootstrap (`init/` — developer machine only)

Run this once (or when rotating the automation client) on your laptop. CI never runs `init/`.

1. Create `init/main.tfvars` (gitignored) with at least:

   ```hcl
   keycloak_url      = "https://auth.example.com/"
   keycloak_username = "admin"
   keycloak_password = "..."
   ```

2. Apply init (`admin-cli` + admin password):

   ```bash
   cd init
   tofu init
   tofu apply -var-file=main.tfvars
   ```

3. Copy the `tofu` client secret from the Keycloak admin console (Clients → `tofu` → Credentials) into the GitHub Environment `apply` secrets (`KC_APPLY_CLIENT_ID`, `KC_APPLY_CLIENT_SECRET`, plus repository secret `KC_URL`) so CI can apply day-2. Create a separate read-only Keycloak client for PR plans (`KC_PLAN_CLIENT_ID`, `KC_PLAN_CLIENT_SECRET`).

## Day-2 (CI only)

Day-2 is **not** meant to be applied from a developer machine. Push or open a PR; [`.github/workflows/keycloak.yml`](.github/workflows/keycloak.yml) handles it:

- **pull_request** → `tofu plan` with **read-only** Keycloak and R2 credentials
- **push to `main`** → `tofu apply -auto-approve` with **write** credentials from the GitHub Environment `apply`

Plan runs from the workflow on `main` (`pull_request_target`). If a PR changes [`.github/workflows/keycloak.yml`](.github/workflows/keycloak.yml), the secret-bearing plan job is skipped and the required check **`tofu-plan`** fails. Secret-free validation still runs in [`.github/workflows/validate.yml`](.github/workflows/validate.yml).

State lives in **Cloudflare R2** (S3-compatible) with OpenTofu client-side encryption. Configure [`backend.tf`](backend.tf): replace `REPLACE_BUCKET` and `REPLACE_ACCOUNT_ID` with your R2 bucket name and Cloudflare account ID.

### R2 prerequisites (once)

1. Create an R2 bucket and enable **versioning**.
2. Create two **bucket-scoped** R2 API tokens:
   - **Plan:** Object Read, plus write/delete on the OpenTofu lockfile object (`*.tflock`) so `tofu plan` can take and release the state lock.
   - **Apply:** Object Read & Write for state and lockfile updates.
3. Generate a strong passphrase for OpenTofu state encryption.

### One-time state migration

If day-2 still has local state, migrate it once from a machine that has that state:

```bash
export AWS_ACCESS_KEY_ID="..."          # R2 Access Key ID
export AWS_SECRET_ACCESS_KEY="..."      # R2 Secret Access Key
export TF_VAR_state_encryption_passphrase="..."
export TF_VAR_automation_client_secret="..."

tofu init -migrate-state
```

After that, leave applies to CI. `init/` state stays on the laptop (not remoted).

### GitHub secrets

Day-2 inputs mirror local `main.tfvars` (gitignored). Plan and apply use different Keycloak and R2 credentials. Do not reuse the write credentials on pull requests.

**Repository secrets** (PR plan, drift, and shared apply inputs):

| Secret | Maps to / purpose |
|--------|-------------------|
| `KC_URL` | `TF_VAR_keycloak_url` |
| `KC_PLAN_CLIENT_ID` | `TF_VAR_automation_client_id` for plan — read-only Keycloak client |
| `KC_PLAN_CLIENT_SECRET` | `TF_VAR_automation_client_secret` for plan |
| `KC_REALM_VIEWER_USERNAME` | `TF_VAR_realm_viewer_username` |
| `KC_REALM_VIEWER_PASSWORD` | `TF_VAR_realm_viewer_password` — required; the module has no default password |
| `R2_PLAN_ACCESS_KEY_ID` | Plan R2 **Access Key ID** (from R2 → Manage R2 API Tokens), not a Cloudflare API token |
| `R2_PLAN_SECRET_ACCESS_KEY` | Matching plan R2 **Secret Access Key** |
| `TF_STATE_PASSPHRASE` | `TF_VAR_state_encryption_passphrase` (≥ 16 chars) |

**Environment `apply` secrets** (push to `main` only; restrict the environment to branch `main`):

| Secret | Maps to / purpose |
|--------|-------------------|
| `KC_APPLY_CLIENT_ID` | `TF_VAR_automation_client_id` for apply — write-capable `tofu` client |
| `KC_APPLY_CLIENT_SECRET` | `TF_VAR_automation_client_secret` for apply |
| `R2_APPLY_ACCESS_KEY_ID` | Apply R2 **Access Key ID** |
| `R2_APPLY_SECRET_ACCESS_KEY` | Matching apply R2 **Secret Access Key** |

The apply job also reads the shared repository secrets (`KC_URL`, viewer credentials, `TF_STATE_PASSPHRASE`). Keep write credentials off repository secrets so a pull-request workflow cannot request them.

The previous names `KC_CLIENT_ID`, `KC_CLIENT_SECRET`, `R2_ACCESS_KEY_ID`, and `R2_SECRET_ACCESS_KEY` are unused after this split.

The plan Keycloak client must be confidential, use a service account, and have read-only admin roles sufficient for `tofu plan` (realm, client, user, and role reads). It must not have the master `admin` role.

### `main` branch protection

Repo files cannot enable GitHub branch protection. After this workflow is on `main`, protect `main` and:

1. Require a pull request before merging.
2. Require the status check **`tofu-plan`** (job name in `Keycloak CI/CD`). Do not require `tofu-plan-run`; that job is skipped when the workflow file changes, and a skipped job counts as success.
3. Optionally require `tofu-validate`.
4. Restrict who can push to `main`.
5. Prefer keeping repository forking disabled. If the repo is public or forking is enabled, require approval for fork pull request workflows, and treat `pull_request_target` plan jobs as untrusted-code execution with the read-only plan credentials.

A PR that edits `.github/workflows/keycloak.yml` is expected to fail `tofu-plan`. Review that workflow change on `main` before relying on plan output again.

## OIDC applications

Edit `applications/<realm>.yaml`. Keys are `client_id` values:

```yaml
my-app:
  display_name: My App
  description: Public PKCE client
  homepage_url: https://app.example.com/
  optional_scopes:
    - plain_email
    - phone
    - address
  valid_redirect_uris:
    - https://app.example.com/*
    - http://localhost:3000/*
  backchannel_logout_url: https://...  # optional
```

Clients are created as `PUBLIC` with PKCE `S256`, `login_theme = "keycloak"`, consent required, and a `hash` protocol mapper. `backchannel_logout_url` is optional; omit it to leave Keycloak back-channel logout unset. Changes land via CI after merge to `main`.

## Security notes

- Keep the admin password and `init/` state on the developer machine; do not put them in CI.
- `*.tfstate` and `*.tfvars` are gitignored — never commit them (`client_secret` lives in state).
- Day-2 state is stored in R2 and encrypted client-side with `TF_STATE_PASSPHRASE`; never commit the passphrase or R2 API keys.
- Rotate the automation client secret if state was ever exposed in git history.
- Rotate the realm viewer password if the old module default was ever used; the password now comes only from `KC_REALM_VIEWER_PASSWORD`.
