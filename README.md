# Janus Keycloak as Code

OpenTofu configuration that provisions [Keycloak](https://www.keycloak.org/) as IAM-as-a-Service for Janus: realms, a read-only master viewer, and public PKCE OIDC clients.

Provider: [`keycloak/keycloak`](https://registry.opentofu.org/providers/keycloak/keycloak) `>= 5.11.0`.

## Layout

| Path | Role | Where it runs |
|------|------|----------------|
| `init/` | Bootstrap: confidential `tofu` client in `master` (admin password) | **Dev machine only** |
| `main.tf` (day-2) | Realms, RO master account, OIDC clients | **Apply container on a VM** |
| `deploy/` | The apply container: polls `main` and runs `tofu apply` | VM |
| `modules/realms` | Realms `prod` (canens), `dev` (proca), `ops` (carna) | via day-2 |
| `modules/realm_master_ro_account` | Read-only `master` user (`view-realm` only) | via day-2 |
| `modules/oidc_clients` | Public PKCE clients from YAML, with `hash` claim mapper | via day-2 |
| `applications/{prod,dev,ops}.yaml` | Per-realm OIDC app definitions | via day-2 |

**Split of responsibility**

- `init/` is applied **only on a developer computer**. It needs the Keycloak admin password and must not run in GitHub Actions. The admin account can then be changed.
- Day-2 (`main.tf` and modules) is applied **only by the container in `deploy/`**, which runs on a VM. Developers change code / YAML and open a PR; GitHub Actions validates it without any credentials, and the container applies `main` after the merge.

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

OpenTofu only selects the theme. Install its JAR in the Keycloak `providers/` directory (and restart the server) **before** merging: the provider checks that the theme exists only at apply time, so the PR checks pass but the apply on `main` fails without it.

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

3. Copy the `tofu` client secret from the Keycloak admin console (Clients → `tofu` → Credentials) into `deploy/secrets.env` on the VM (see below).

## Day-2 (apply container)

The container in [`deploy/`](deploy/) checks `main` every 2 minutes and runs `tofu apply` when there is a new commit. It needs no inbound port. A failed apply is retried every 15 minutes, or as soon as a new commit lands. GitHub holds no credentials: [`keycloak.yml`](.github/workflows/keycloak.yml) only runs `tofu fmt -check`, `tofu validate`, and the container's tests.

Each commit that the container applies gets a `keycloak/apply` status on GitHub: pending, then success or failure. When several commits land between two checks, only the latest is applied and gets a status. Statuses are public, so they never include `tofu` output; read the container logs for the cause of a failure.

Anyone who can merge to `main` controls what the container runs, so protect that branch.

### Install on the VM

Create a GitHub [fine-grained token](https://github.com/settings/personal-access-tokens/new) with `janus-iam` as resource owner, access to this repository only, and the single permission **Commit statuses: Read and write**. It goes in `secrets.env` as `GITHUB_TOKEN`. Replace it before it expires: applies continue without it, but results are only posted once it is valid again.

The VM needs Docker with the Compose plugin, and outbound HTTPS to GitHub, `registry.opentofu.org`, R2, and Keycloak.

```bash
git clone https://github.com/janus-iam/kac.git && cd kac/deploy
```

```bash
sudo install -m 600 -o 10001 secrets.env.example secrets.env
```

```bash
sudo nano secrets.env
```

```bash
docker compose up -d --build
```

The container runs as uid 10001, which must be able to read `secrets.env`. Restart it after changing that file. It applies `main` as soon as it starts.

### Operate

Run these from `deploy/`:

| Command | Effect |
|---------|--------|
| `docker compose logs -f` | Follow applies |
| `docker compose exec kac kac plan [branch]` | Plan `main`, or a PR branch before merging it. Planning runs that branch's code with the credentials, so review it first |
| `docker compose exec kac kac apply` | Apply `main` now |
| `docker compose exec kac kac drift` | Compare live Keycloak with the state (exit code 2 = drift) |
| `git pull && docker compose up -d --build` | Update the container itself; it does not update on its own |

Set `DISCORD_WEBHOOK_URL` in `secrets.env` to get an alert when an apply fails, a status cannot be posted, or `kac drift` finds a difference. For a daily drift check, run `docker compose exec -T kac kac drift` from the VM's cron.

### State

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

After that, leave applies to the container. `init/` state stays on the laptop (not remoted).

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

Clients are created as `PUBLIC` with PKCE `S256`, `login_theme = "janus"`, consent required, and a `hash` protocol mapper. `backchannel_logout_url` is optional; omit it to leave Keycloak back-channel logout unset. Changes are applied by the container after merge to `main`.

## Security notes

- Keep the admin password and `init/` state on the developer machine; do not put them in GitHub or on the apply VM.
- `*.tfstate` and `*.tfvars` are gitignored — never commit them (`client_secret` lives in state).
- Day-2 state is stored in R2 and encrypted client-side with `TF_VAR_state_encryption_passphrase`; never commit the passphrase or R2 API keys.
- Rotate the automation client secret if state was ever exposed in git history.
