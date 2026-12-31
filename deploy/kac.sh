#!/usr/bin/env bash
# Applies the day-2 OpenTofu configuration from a Git branch.
#
#   kac watch         apply each new commit of $BRANCH (default)
#   kac apply         apply $BRANCH once, now
#   kac plan [ref]    plan $BRANCH, or another branch, without applying
#   kac drift         compare live Keycloak with the state
set -euo pipefail

REPO_URL="${REPO_URL:?REPO_URL is not set}"
BRANCH="${BRANCH:-main}"
POLL_INTERVAL="${POLL_INTERVAL:-120}"
RETRY_INTERVAL="${RETRY_INTERVAL:-900}"
SECRETS_FILE="${SECRETS_FILE:-/run/secrets/kac_env}"
WORK_DIR="${WORK_DIR:-/work}"

CHECKOUT="$WORK_DIR/repo"
APPLIED_FILE="$WORK_DIR/applied-commit"
export AWS_EC2_METADATA_DISABLED=true TF_INPUT=0 GIT_TERMINAL_PROMPT=0

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }

# Parsed rather than sourced, so that secrets can contain any character.
load_secrets() {
  local line name missing=0
  if [[ ! -r "$SECRETS_FILE" ]]; then
    log "ERROR: cannot read $SECRETS_FILE (it must be readable by uid $(id -u))"
    exit 1
  fi
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    [[ "$line" =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] || continue
    export "${BASH_REMATCH[1]}=${BASH_REMATCH[2]}"
  done <"$SECRETS_FILE"

  for name in \
    AWS_ACCESS_KEY_ID \
    AWS_SECRET_ACCESS_KEY \
    TF_VAR_keycloak_url \
    TF_VAR_automation_client_id \
    TF_VAR_automation_client_secret \
    TF_VAR_realm_viewer_username \
    TF_VAR_realm_viewer_password \
    TF_VAR_state_encryption_passphrase; do
    if [[ -z "${!name:-}" ]]; then
      log "ERROR: $name is missing or empty in the secrets file"
      missing=1
    fi
  done
  [[ "$missing" -eq 0 ]] || exit 1
}

# Alerts never include tofu output: it can contain sensitive values.
notify() {
  log "$1"
  [[ -n "${DISCORD_WEBHOOK_URL:-}" ]] || return 0
  jq -n --arg text "$1" '{username: "janus-kac", content: $text}' |
    curl -fsS --max-time 20 -H 'Content-Type: application/json' -d @- "$DISCORD_WEBHOOK_URL" ||
    log "WARNING: could not send the Discord alert"
}

remote_commit() {
  local out
  out="$(timeout 60 git ls-remote --exit-code "$REPO_URL" "refs/heads/$1")" || return 1
  printf '%s\n' "${out%%[[:space:]]*}"
}

# The steps are chained with && because callers use these functions in
# conditions, where bash ignores "set -e".
checkout() {
  { [[ -d "$CHECKOUT/.git" ]] || git init -q "$CHECKOUT"; } &&
    cd "$CHECKOUT" &&
    timeout 300 git fetch -q --depth 1 "$REPO_URL" "refs/heads/$1" &&
    git checkout -q --force --detach FETCH_HEAD &&
    git clean -qfd &&
    tofu init -no-color -lockfile=readonly
}

# One tofu run at a time in the shared checkout, including "docker compose exec".
lock() {
  exec 9>"$WORK_DIR/lock"
  flock 9
}

unlock() { exec 9>&-; }

apply() {
  local commit status=0
  lock
  if checkout "$BRANCH" && commit="$(git rev-parse HEAD)"; then
    log "Applying $commit"
    if tofu apply -auto-approve -no-color; then
      printf '%s\n' "$commit" >"$APPLIED_FILE"
      log "Applied $commit"
    else
      status=1
    fi
  else
    status=1
  fi
  unlock
  return "$status"
}

plan() {
  lock
  checkout "${1:-$BRANCH}"
  tofu plan -no-color
}

drift() {
  local status=0
  lock
  checkout "$BRANCH"
  tofu plan -refresh-only -detailed-exitcode -no-color || status=$?
  case "$status" in
    0) log "No drift" ;;
    2) notify "Keycloak drift detected: live Keycloak differs from the OpenTofu state." ;;
    *) notify "Keycloak drift check failed. See the container output." ;;
  esac
  return "$status"
}

# Interruptible sleep, so that the container stops at once when idle.
pause() {
  sleep "$1" &
  wait $!
}

watch() {
  local commit applied alerted="" unreachable=0
  # Bash runs this trap after the current command, so an apply is not cut short.
  trap 'log "Stopping"; exit 0' TERM INT
  log "Watching $BRANCH of $REPO_URL every ${POLL_INTERVAL}s"
  while true; do
    if ! commit="$(remote_commit "$BRANCH")"; then
      unreachable=$((unreachable + 1))
      log "WARNING: could not read $BRANCH from $REPO_URL"
      [[ "$unreachable" -ne 10 ]] || notify "janus-kac cannot reach the Git repository."
      pause "$POLL_INTERVAL"
      continue
    fi
    unreachable=0
    applied="$(cat "$APPLIED_FILE" 2>/dev/null || true)"
    if [[ "$commit" != "$applied" ]]; then
      if apply; then
        [[ -z "$alerted" ]] || notify "Keycloak apply works again (${commit:0:12})."
        alerted=""
      else
        # One alert per commit, not one per retry.
        [[ "$alerted" == "$commit" ]] ||
          notify "Keycloak apply failed for ${commit:0:12}. See the container logs."
        alerted="$commit"
        pause "$RETRY_INTERVAL"
        continue
      fi
    fi
    pause "$POLL_INTERVAL"
  done
}

command="${1:-watch}"
shift || true
case "$command" in
  watch | apply | plan | drift)
    load_secrets
    "$command" "$@"
    ;;
  *)
    echo "Usage: kac [watch | apply | plan [branch] | drift]" >&2
    exit 64
    ;;
esac
