# Janus Keycloak as Code

OpenTofu configuration for the Janus [Keycloak](https://www.keycloak.org/): realms, a read-only viewer account, and OIDC clients.

| Path | Role | Runs on |
|------|------|---------|
| `init/` | Creates the `tofu` automation client, using the admin password | Your laptop, once |
| `main.tf`, `modules/`, `applications/` | Realms, viewer account, OIDC clients ("day-2") | Container on a VM |
| `deploy/` | That container: applies each new commit of `main` | VM |

GitHub Actions only validates the code and holds no credentials.

## Add or change an application

Edit `applications/<realm>.yaml` and open a PR. Comment `/plan` on it to see what would change; it is applied after the merge.

```yaml
my-app: # client_id
  display_name: My App
  description: Public PKCE client
  homepage_url: https://app.example.com/
  valid_redirect_uris:
    - https://app.example.com/*
  optional_scopes: # optional
    - plain_email
    - phone
    - address
  backchannel_logout_url: https://app.example.com/logout # optional
```

Clients are public, with PKCE `S256` and user consent required.

## Realms

| Realm | Display name | Purpose |
|-------|--------------|---------|
| `prod` | canens | App users |
| `dev` | proca | Same as `prod`, for testing |
| `ops` | carna | Management apps (e.g. Traefik) |

`prod` and `dev` users have two admin-only attributes: `hash`, always sent to clients, and `picture` (such as `1.jpg`), sent when the `picture` scope is requested.

All three realms use the [`janus` theme](https://github.com/janus-iam/keycloak-theme). Install it on the server **before** applying, otherwise the apply fails.

## Setup

### 1. Bootstrap, on your laptop

Create `init/main.tfvars` (gitignored):

```hcl
keycloak_url      = "https://auth.example.com"
keycloak_username = "admin"
keycloak_password = "..."
realm_id          = "master"
client_id         = "tofu"
client_name       = "OpenTofu"
```

```bash
cd init && tofu init && tofu apply -var-file=main.tfvars
```

The secret for the next step is in the Keycloak admin console: **master → Clients → tofu → Credentials**.

### 2. State storage and GitHub App

- **Cloudflare R2:** a bucket with versioning, matching [`backend.tf`](backend.tf), and an API token with read and write access to that bucket only.
- **GitHub App:** [create it](https://github.com/organizations/janus-iam/settings/apps/new) under `janus-iam`:
  1. Uncheck **Webhook → Active**.
  2. Set two repository permissions to **Read and write**: **Commit statuses** and **Pull requests**.
  3. Create the app, note its **App ID** and generate a private key.
  4. Under **Install App**, install it on this repository only.

### 3. Container, on the VM

Requires Docker with Compose.

```bash
git clone https://github.com/janus-iam/kac.git && cd kac/deploy
```

```bash
sudo install -m 600 -o 10001 secrets.env.example secrets.env
```

Copy the app's private key to the VM, then:

```bash
sudo install -m 600 -o 10001 <downloaded-key>.pem github-app.pem
```

Fill in `secrets.env` (`sudo nano secrets.env`), then start the container. It applies `main` immediately.

```bash
docker compose up -d --build
```

## Operate

The container checks `main` every 20 seconds and posts a `keycloak/apply` status on the commit it applies. Failed applies are retried every 15 minutes; the cause is in the logs.

### Plan a pull request

Comment `/plan` (or `@<app-name> plan`) on the PR. The container merges the PR into `main` locally, plans the result, and replies with the number of changes. The full plan is in the logs, because this repository is public.

- **Review the code first:** a plan runs it next to the Keycloak credentials.
- Only the users in `PLAN_USERS` ([`compose.yaml`](deploy/compose.yaml)) can ask. Edited comments are ignored: post a new one.
- For a PR from a fork, add the full commit that you reviewed: `/plan <40-character commit>`.

### Commands

Run these from `deploy/`:

| Command | Effect |
|---------|--------|
| `docker compose logs -f` | Follow applies |
| `docker compose exec kac kac plan [branch]` | Plan `main`, or a branch merged into it. Review the branch first |
| `docker compose exec kac kac apply` | Apply `main` now |
| `docker compose exec kac kac drift` | Compare live Keycloak with the state |
| `docker compose restart` | Load changes to `secrets.env` or `github-app.pem` |
| `git pull && docker compose up -d --build` | Update the container |

## Security

- Protect `main`: whoever can merge controls Keycloak and the container.
- Keep the admin password and the `init/` state on your laptop only.
- Never commit state, `*.tfvars`, `secrets.env` or `github-app.pem`. If one leaks, rotate its credentials.
- Keep a copy of the state passphrase in a password manager: without it, the state is lost.
