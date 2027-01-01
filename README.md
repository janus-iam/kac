# Janus Keycloak as Code

OpenTofu configuration for the Janus [Keycloak](https://www.keycloak.org/): realms, a read-only viewer account, and OIDC clients.

| Path | Role | Runs on |
|------|------|---------|
| `init/` | Creates the `tofu` automation client, using the admin password | Your laptop, once |
| `main.tf`, `modules/`, `applications/` | Realms, viewer account, OIDC clients ("day-2") | Container on a VM |
| `deploy/` | That container: applies each new commit of `main` | VM |

GitHub Actions only validates the code and holds no credentials.

## Add or change an application

Edit `applications/<realm>.yaml` and open a PR. [Ask for a plan](#plan-a-pull-request) to see what would change; it is applied after the merge.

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
  1. Webhook URL: `https://<your-domain>/webhook`, with a secret from `openssl rand -hex 32`.
  2. Repository permissions: **Commit statuses** and **Pull requests** read and write, **Contents** and **Issues** read-only.
  3. Events: **Push** and **Issue comment**.
  4. Create it, note its **App ID**, generate a private key, and install the app on this repository only.

### 3. Container, on the VM

Requires Docker with Compose 2.30 or later, and a reverse proxy that provides HTTPS.

```bash
git clone https://github.com/janus-iam/kac.git && cd kac/deploy
```

```bash
install -m 600 secrets.env.example secrets.env
```

Fill in `secrets.env` (each setting is described in [`.env.schema`](deploy/.env.schema)), and copy the app's private key to `github-app.pem`. The container reads the key as user 10001:

```bash
sudo chown 10001 github-app.pem && sudo chmod 400 github-app.pem
```

Make the reverse proxy forward `/webhook`, and only that path, to `127.0.0.1:3000`. Then start the container. It applies `main` immediately.

```bash
docker compose up -d
```

The image is [published](https://github.com/janus-iam/kac/pkgs/container/kac) by GitHub Actions on each change of `deploy/` in `main`. If the download is refused, make the package public in its settings: it contains no secret.

## Operate

Each push to `main` is applied, and gets a `keycloak/apply` status. The cause of a failure is in the logs. Failed applies are not retried: restart the container to try again.

### Plan a pull request

Review the PR, then comment `/plan <commit SHA>` with the full SHA of the commit that you reviewed. The app merges it into `main` locally, plans the result, and replies with the number of changes. The full plan is in the logs, because this repository is public.

- **Review the code first:** a plan runs it next to the Keycloak credentials. The app refuses if a newer commit was pushed since.
- Only the users in `PLAN_USERS` ([`.env.schema`](deploy/.env.schema)) can ask.

### Commands

Run these from `deploy/`:

| Command | Effect |
|---------|--------|
| `docker compose logs -f` | Follow plans and applies |
| `docker compose restart` | Apply `main` again |
| `docker compose up -d --force-recreate` | Load changes to `secrets.env` or `github-app.pem` |
| `docker compose exec -w /work/apply kac tofu plan -refresh-only` | Compare live Keycloak with the state |
| `git pull && docker compose pull && docker compose up -d` | Update the app |

If a webhook was missed, resend it from the app's settings, under **Advanced → Recent Deliveries**.

The app is in [`deploy/`](deploy/): `app.ts` handles GitHub events with [Octokit](https://github.com/octokit/octokit.js), `plan.ts` holds the rules for `/plan`, and `tofu.ts` runs `git` and `tofu`. It is written in TypeScript and runs on [Bun](https://bun.sh). [varlock](https://varlock.dev) checks the settings at startup and hides secrets in the app's own logs, but not in the output of `tofu`. Check the app with `bun install && bun run lint && bun run typecheck && bun test`.

## Security

- Protect `main`: whoever can merge controls Keycloak and the container.
- Keep the admin password and the `init/` state on your laptop only.
- Never commit state, `*.tfvars`, `secrets.env` or `github-app.pem`. If one leaks, rotate its credentials.
- Keep a copy of the state passphrase in a password manager: without it, the state is lost.
