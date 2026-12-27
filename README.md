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

### Theme

Every realm uses the `janus` theme from [janus-iam/keycloak-theme](https://github.com/janus-iam/keycloak-theme) for its login, account, admin, and email pages. The name is set once, as `local.theme` in [`main.tf`](main.tf).

OpenTofu only selects the theme. Install its JAR in the Keycloak `providers/` directory (and restart the server) **before** merging: the provider checks that the theme exists only at apply time, so the PR checks and the plan pass but the apply on `main` fails without it.

The `master` realm is not managed here. To theme the main admin console, set **master → Realm settings → Themes → Admin Console theme** to `janus` by hand.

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

3. Copy the `tofu` client secret from the Keycloak admin console (Clients → `tofu` → Credentials) into the `production` GitHub environment secrets (`KC_CLIENT_ID`, `KC_CLIENT_SECRET`, plus `KC_URL`) so CI can run day-2.

## Day-2 (CI only)

Day-2 is **not** meant to be applied from a developer machine. CI handles it:

- **pull_request** → `tofu fmt -check` and `tofu validate`, without secrets ([`validate.yml`](.github/workflows/validate.yml))
- **push to `main`** → `tofu plan`, then `tofu apply` if there are changes ([`keycloak.yml`](.github/workflows/keycloak.yml)). Each job waits for approval in the `production` environment; read the plan log before approving the apply. Apply plans again when it runs, so changes made directly in Keycloak in between are not in the log you read.

Pull requests get no plan on purpose: `tofu plan` can run code from the pull request, which would expose the secrets.

State lives in **Cloudflare R2** (S3-compatible) with OpenTofu client-side encryption. Configure [`backend.tf`](backend.tf): replace `REPLACE_BUCKET` and `REPLACE_ACCOUNT_ID` with your R2 bucket name and Cloudflare account ID.

### R2 prerequisites (once)

1. Create an R2 bucket and enable **versioning**.
2. Create a **bucket-scoped** R2 API token with Object Read & Write.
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

Day-2 inputs mirror local `main.tfvars` (gitignored). Set these as secrets of the `production` **environment**, never as repository or organization secrets: any branch can read those.

Set up the environment **before** merging workflow changes that use it. GitHub creates a missing environment without any protection.

1. Settings → Environments → create `production`, add required reviewers, and restrict deployments to the `main` branch.
2. Add the secrets below to it.
3. Once a run on `main` succeeds, delete the repository-level copies.
4. Protect `main` with a ruleset: require a pull request and the `tofu-validate` check, and block force pushes.


| Secret | Maps to / purpose |
|--------|-------------------|
| `KC_URL` | `TF_VAR_keycloak_url` |
| `KC_CLIENT_ID` | `TF_VAR_automation_client_id` |
| `KC_CLIENT_SECRET` | `TF_VAR_automation_client_secret` |
| `KC_REALM_VIEWER_USERNAME` | `TF_VAR_realm_viewer_username` |
| `KC_REALM_VIEWER_PASSWORD` | `TF_VAR_realm_viewer_password` |
| `R2_ACCESS_KEY_ID` | `AWS_ACCESS_KEY_ID` — R2 **Access Key ID** (from R2 → Manage R2 API Tokens), not a Cloudflare API token |
| `R2_SECRET_ACCESS_KEY` | `AWS_SECRET_ACCESS_KEY` — matching R2 **Secret Access Key** |
| `TF_STATE_PASSPHRASE` | `TF_VAR_state_encryption_passphrase` (≥ 16 chars) |
| `DISCORD_WEBHOOK_URL` | Drift alerts |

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

Clients are created as `PUBLIC` with PKCE `S256`, `login_theme = "janus"`, consent required, and a `hash` protocol mapper. `backchannel_logout_url` is optional; omit it to leave Keycloak back-channel logout unset. Changes land via CI after merge to `main`.

## Security notes

- Keep the admin password and `init/` state on the developer machine; do not put them in CI.
- `*.tfstate` and `*.tfvars` are gitignored — never commit them (`client_secret` lives in state).
- Day-2 state is stored in R2 and encrypted client-side with `TF_STATE_PASSPHRASE`; never commit the passphrase or R2 API keys.
- Rotate the automation client secret if state was ever exposed in git history.
