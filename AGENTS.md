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
| Day-2 | root `main.tf` + `modules/` | **Apply container on a VM only** (`deploy/`, client `tofu` credentials) |

GitHub Actions only checks formatting and validity: do **not** add credentials, `tofu plan`, or `tofu apply` to it. Do **not** give `init/` credentials to the container. Do **not** instruct developers to apply day-2 locally as the normal path.

## Layout

- `init/` — creates confidential Keycloak client `tofu` in `master` + admin role
- `modules/realms` — `prod` (canens), `dev` (proca), `ops` (carna)
- `modules/realm_master_ro_account` — read-only master user (`view-realm` only)
- `modules/oidc_clients` — public PKCE clients from YAML
- `applications/{prod,dev,ops}.yaml` — app definitions per realm
- `deploy/` — GitHub App in a container (TypeScript, Bun, Octokit, webhooks): applies `main` on push and posts a commit status, and answers `/plan` comments on PRs. `app.ts` (GitHub), `plan.ts` (rules for `/plan`), `tofu.ts` (git and tofu), `.env.schema` (settings, checked by varlock: declare every new variable there, never a secret value). Keep it small and idiomatic: prefer what Octokit provides over custom code

## Conventions

### OpenTofu / Keycloak

- Automation client id default: `tofu` (not `terraform`)
- OIDC app clients: `access_type = "PUBLIC"`, `pkce_code_challenge_method = "S256"`, `login_theme = "janus"`
- Prefer modules under `modules/`; wire them from root `main.tf`
- Prefer `for_each` over `count`
- No `outputs.tf` in this repo — do not reintroduce outputs unless asked
- Do not commit `*.tfstate`, `*.tfvars`, or secrets

### Realms

- **prod/dev**: user attributes `hash` and `picture` (admin-only edit); `picture` defaults to `1.jpg`, pattern `digits.jpg` with optional `?v=`; `hash` in default OIDC via profile/client mapper; `picture` via optional `picture` scope
- **ops**: management apps / Traefik OIDC; `ssl_required = "external"` hardcoded
- **all realms**: login, account, admin, and email themes are `janus` (`local.theme` in root `main.tf`), from [janus-iam/keycloak-theme](https://github.com/janus-iam/keycloak-theme); it must be installed on the server before apply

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

# Test the apply container
cd deploy && bun install && bun run format && bun run lint && bun run typecheck && bun test

# Day-2 local debug only (normally the apply container)
just apply-main <client-secret>
```

CI: `.github/workflows/keycloak.yml` — `tofu fmt -check`, `tofu validate`, and the `deploy/` checks (oxfmt, oxlint, types, tests), without secrets. `.github/workflows/container.yml` builds the `deploy/` image for arm64 only, and publishes it from `main` as `ghcr.io/janus-iam/kac` with the built-in `GITHUB_TOKEN`. Credentials live only in `deploy/secrets.env` on the VM (gitignored).

## Security

- Never put any credential in GitHub, nor the Keycloak admin password or `init/` state on the apply VM
- `deploy/` must not send `tofu` output to alerts, commit statuses, or PR comments (the repo is public), and must only auto-apply `main`
- Load varlock with `import 'varlock/auto-load'`, not `varlock run`: that one forwards the stop signal to `tofu` and interrupts a running apply
- `/plan` runs a PR's code next to the credentials: keep it limited to `PLAN_USERS`, to new comments (not edited ones), and to an explicit full commit SHA, on every PR
- Workflows: pin every action to a commit SHA, with its version in a comment (Renovate updates both)
- Treat state as sensitive (`client_secret` is stored there)
- Rotate automation client secret if state leaked

## Style

Follow `.agents/skills/terraform-style-guide` for HCL style, but say **OpenTofu** / run **`tofu`** in user-facing text and scripts for this project.
