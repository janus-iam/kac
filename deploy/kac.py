#!/usr/bin/env python3
"""Applies the day-2 OpenTofu configuration from a Git branch.

  kac watch           apply each new commit of $BRANCH (default)
  kac apply           apply $BRANCH once, now
  kac plan [branch]   plan $BRANCH, or another branch, without applying
  kac drift           compare live Keycloak with the state

"watch" also answers "/plan" comments on pull requests. GitHub is polled, as a
GitHub App without webhooks, so nothing is exposed.

Few dependencies on purpose: this runs next to Keycloak admin credentials.
"""

import argparse
import contextlib
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt

REQUIRED_SECRETS = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "GITHUB_APP_ID",
    "TF_VAR_keycloak_url",
    "TF_VAR_automation_client_id",
    "TF_VAR_automation_client_secret",
    "TF_VAR_realm_viewer_username",
    "TF_VAR_realm_viewer_password",
    "TF_VAR_state_encryption_passphrase",
)
# Used by this program only, so not passed to git and tofu.
OWN_SECRETS = ("GITHUB_APP_ID", "DISCORD_WEBHOOK_URL")
STATUS_CONTEXT = "keycloak/apply"
UNREACHABLE_ALERT_AFTER = 20 * 60
GITHUB_ALERT_INTERVAL = 6 * 3600
# After GitHub refuses a request or cannot be reached, leave it alone this long.
GITHUB_BACKOFF = 120
# GitHub can list a comment a little late, so look back this far each time.
COMMENTS_OVERLAP = timedelta(minutes=2)
PLAN_TIMEOUT = 300


class KacError(Exception):
    """An expected failure, reported without a traceback."""


class GitHubError(Exception):
    """GitHub refused a request, or could not be reached."""


def log(message):
    print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), message, flush=True)


def parse_secrets(text):
    """Parse NAME=value lines. Values are literal: no quoting, no escaping."""
    secrets = {}
    for line in text.splitlines():
        match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", line)
        if match:
            secrets[match[1]] = match[2]
    return secrets


def read_secret_file(path):
    try:
        return path.read_text()
    except OSError as error:
        raise KacError(
            f"cannot read {path} (it must be readable by uid {os.getuid()}): {error.strerror}"
        ) from error


def load_secrets(path):
    secrets = parse_secrets(read_secret_file(path))
    missing = [name for name in REQUIRED_SECRETS if not secrets.get(name)]
    if missing:
        raise KacError(f"missing or empty in the secrets file: {', '.join(missing)}")
    return secrets


def request_json(url, payload=None, headers=None):
    """GET, or POST when there is a payload. Return the decoded answer."""
    request = urllib.request.Request(
        url,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "User-Agent": "janus-kac",
            **(headers or {}),
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        body = response.read()
    return json.loads(body) if body else None


def parse_time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def format_time(value):
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class GitHub:
    """The API of one repository, as an installation of a GitHub App."""

    def __init__(self, api_url, repository, app_id, private_key):
        self.api_url = api_url
        self.repository = repository
        self.app_id = app_id
        self.private_key = private_key
        self.slug = None
        self.token = None
        self.token_expires = 0
        self.retry_at = 0

    def backing_off(self):
        return time.time() < self.retry_at

    def call(self, path, payload=None, token=None):
        if self.backing_off():
            raise GitHubError("waiting before trying again")
        try:
            return request_json(
                f"{self.api_url}{path}",
                payload,
                {
                    "Authorization": f"Bearer {token or self.installation_token()}",
                    "Accept": "application/vnd.github+json",
                },
            )
        except urllib.error.HTTPError as error:
            if error.code == 401:
                self.token = None
            if error.code in (401, 403, 429) or error.code >= 500:
                self.retry_at = time.time() + GITHUB_BACKOFF
            raise GitHubError(f"HTTP {error.code} on {path.split('?')[0]}") from error
        except (OSError, ValueError) as error:
            self.retry_at = time.time() + GITHUB_BACKOFF
            raise GitHubError(type(error).__name__) from error

    def repo(self, path, payload=None):
        return self.call(f"/repos/{self.repository}{path}", payload)

    def app_token(self):
        now = int(time.time())
        # Backdated and short-lived, in case the clocks differ.
        claims = {"iss": self.app_id, "iat": now - 60, "exp": now + 540}
        try:
            return jwt.encode(claims, self.private_key, algorithm="RS256")
        except (ValueError, TypeError, jwt.PyJWTError) as error:
            raise GitHubError("the private key of the GitHub App is invalid") from error

    def installation_token(self):
        """A token for this repository only. GitHub makes it valid for one hour."""
        if not self.token or time.time() > self.token_expires - 300:
            try:
                self.log_in()
            except GitHubError:
                self.retry_at = time.time() + GITHUB_BACKOFF
                raise
        return self.token

    def log_in(self):
        app_token = self.app_token()
        self.slug = self.call("/app", token=app_token)["slug"].lower()
        installation = self.call(
            f"/repos/{self.repository}/installation", token=app_token
        )
        answer = self.call(
            f"/app/installations/{installation['id']}/access_tokens",
            {
                "repositories": [self.repository.split("/")[1]],
                "permissions": {"statuses": "write", "pull_requests": "write"},
            },
            token=app_token,
        )
        self.token = answer["token"]
        self.token_expires = parse_time(answer["expires_at"]).timestamp()

    def comments_since(self, since):
        """Issue and pull request comments updated since then, oldest first."""
        for page in range(1, 11):
            query = urllib.parse.urlencode(
                {
                    "since": format_time(since),
                    "sort": "updated",
                    "direction": "asc",
                    "per_page": 100,
                    "page": page,
                }
            )
            comments = self.repo(f"/issues/comments?{query}")
            yield from comments
            if len(comments) < 100:
                return


def parse_plan_command(body, slug):
    """Return None without a command, else the requested commit or an empty string."""
    command = rf"(?:/plan|@{re.escape(slug)}\s+plan)(?:\s+([0-9a-f]{{7,40}}))?\s*"
    for line in body.splitlines():
        match = re.fullmatch(command, line, re.IGNORECASE)
        if match:
            return (match[1] or "").lower()
    return None


def summarize_plan(plan):
    """Counts only: the plan itself can contain sensitive values."""
    counts = dict.fromkeys(("import", "add", "change", "destroy"), 0)
    for resource in plan.get("resource_changes", []):
        change = resource["change"]
        counts["import"] += bool(change.get("importing"))
        counts["add"] += "create" in change["actions"]
        counts["change"] += "update" in change["actions"]
        counts["destroy"] += "delete" in change["actions"]
    if not counts["import"]:
        del counts["import"]
    if not any(counts.values()):
        return "no changes"
    return ", ".join(f"{count} to {action}" for action, count in counts.items())


@dataclass
class State:
    """What must survive a restart of the container."""

    applied: str = ""
    failed: str = ""
    retry_at: float = 0
    # Results that GitHub has not accepted yet: commit -> [state, description]
    unsent: dict = field(default_factory=dict)
    # Comments: where to resume reading, and those already read (id -> time)
    comments_since: str = ""
    comments_seen: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path):
        try:
            return cls(**json.loads(path.read_text()))
        except FileNotFoundError:
            return cls()
        except (ValueError, TypeError):
            log(f"WARNING: ignoring invalid {path}")
            return cls()

    def save(self, path):
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(vars(self)))
        temporary.replace(path)


class Kac:
    def __init__(self, env, secrets, private_key):
        self.repo_url = env["REPO_URL"]
        self.repository = env["GITHUB_REPOSITORY"]
        self.github = GitHub(
            env.get("GITHUB_API_URL", "https://api.github.com"),
            self.repository,
            secrets["GITHUB_APP_ID"],
            private_key,
        )
        self.plan_users = set(env.get("PLAN_USERS", "").lower().replace(",", " ").split())
        self.branch = env.get("BRANCH", "main")
        self.poll_interval = int(env.get("POLL_INTERVAL", "20"))
        self.retry_interval = int(env.get("RETRY_INTERVAL", "900"))
        self.work_dir = Path(env.get("WORK_DIR", "/work"))
        self.checkout_dir = self.work_dir / "repo"
        # Apart, so that a planned branch leaves nothing behind for an apply.
        self.plan_dir = self.work_dir / "plan"
        self.state_file = self.work_dir / "state.json"
        self.discord_url = secrets.get("DISCORD_WEBHOOK_URL")
        self.child_env = {
            **env,
            **{k: v for k, v in secrets.items() if k not in OWN_SECRETS},
            "AWS_EC2_METADATA_DISABLED": "true",
            "GIT_TERMINAL_PROMPT": "0",
            "TF_INPUT": "0",
        }
        self.stopping = False
        self.github_alert_at = 0

    # --- Commands run in the checkout ---

    def git(self, *args, timeout=60, **kwargs):
        try:
            return subprocess.run(
                ["git", *args],
                env=self.child_env,
                check=True,
                text=True,
                timeout=timeout,
                **kwargs,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            raise KacError(f"git {args[0]} failed") from error

    def tofu(self, directory, command, *args, timeout=None, **kwargs):
        process = subprocess.Popen(
            ["tofu", command, "-no-color", *args],
            cwd=directory,
            env=self.child_env,
            **kwargs,
        )
        try:
            output, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            # Interrupted first, so that tofu releases the state lock.
            process.send_signal(signal.SIGINT)
            try:
                process.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
            raise KacError(f"tofu {command} timed out") from None
        return process.returncode, output

    def remote_commit(self, branch):
        ref = f"refs/heads/{branch}"
        output = self.git(
            "ls-remote", "--exit-code", self.repo_url, ref, stdout=subprocess.PIPE
        ).stdout
        return output.split()[0]

    def checkout(self, directory, commit):
        if not (directory / ".git").is_dir():
            self.git("init", "-q", str(directory))
        in_directory = ("-C", str(directory))
        self.git(*in_directory, "fetch", "-q", self.repo_url, commit, timeout=300)
        self.git(*in_directory, "checkout", "-q", "--force", "--detach", commit)
        self.git(*in_directory, "clean", "-qfd")

    def init(self, directory):
        code, _ = self.tofu(directory, "init", "-lockfile=readonly", timeout=PLAN_TIMEOUT)
        if code != 0:
            raise KacError("tofu init failed")

    def plan_commit(self, commit):
        """Plan the result of merging a commit into $BRANCH. Return a summary.

        Planning the commit alone would show what $BRANCH gained since as
        changes to undo.
        """
        shutil.rmtree(self.plan_dir, ignore_errors=True)
        try:
            self.checkout(self.plan_dir, self.remote_commit(self.branch))
            self.git("-C", str(self.plan_dir), "fetch", "-q", self.repo_url, commit)
            try:
                self.git(
                    "-C", str(self.plan_dir),
                    "-c", "user.name=janus-kac", "-c", "user.email=janus-kac@localhost",
                    "merge", "-q", "--no-edit", commit,
                )  # fmt: skip
            except KacError as error:
                raise KacError(f"it conflicts with {self.branch}") from error
            self.init(self.plan_dir)
            # Encrypted, by the "plan" block of backend.tf.
            code, _ = self.tofu(
                self.plan_dir, "plan", "-out=kac.tfplan", timeout=PLAN_TIMEOUT
            )
            if code != 0:
                raise KacError("tofu plan failed")
            code, output = self.tofu(
                self.plan_dir, "show", "-json", "kac.tfplan",
                timeout=PLAN_TIMEOUT, stdout=subprocess.PIPE, text=True,
            )  # fmt: skip
            if code != 0:
                raise KacError("tofu show failed")
            return summarize_plan(json.loads(output))
        finally:
            shutil.rmtree(self.plan_dir, ignore_errors=True)

    @contextlib.contextmanager
    def lock(self):
        """One run at a time, including those from "docker compose exec"."""
        with open(self.work_dir / "lock", "w") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            yield

    # --- Reporting. Never include tofu output: statuses and comments are public. ---

    def notify(self, message):
        log(message)
        if not self.discord_url:
            return
        try:
            request_json(self.discord_url, {"username": "janus-kac", "content": message})
        except (OSError, ValueError) as error:
            # Not the error text: it could contain the webhook URL.
            log(f"WARNING: could not send the Discord alert ({type(error).__name__})")

    def github_failed(self, error):
        log(f"WARNING: GitHub: {error}")
        if time.time() >= self.github_alert_at:
            self.github_alert_at = time.time() + GITHUB_ALERT_INTERVAL
            self.notify(
                "janus-kac cannot use the GitHub API, so statuses and /plan may not "
                "work. Applies continue. See the container logs."
            )

    def post_status(self, commit, state, description):
        try:
            self.github.repo(
                f"/statuses/{commit}",
                {
                    "state": state,
                    "description": description,
                    "context": STATUS_CONTEXT,
                },
            )
        except GitHubError as error:
            self.github_failed(error)
            return False
        return True

    def send_results(self, state):
        """Post the queued results. Those that GitHub refuses stay queued."""
        if self.github.backing_off():
            return
        for commit, (result, description) in list(state.unsent.items()):
            if not self.post_status(commit, result, description):
                return
            del state.unsent[commit]
            state.save(self.state_file)

    # --- "/plan" comments. The caller holds the lock. ---

    def answer_comments(self, state):
        if not self.plan_users or self.github.backing_off():
            return
        if not state.comments_since:
            # First start: leave the existing comments alone.
            state.comments_since = format_time(datetime.now(timezone.utc))
            state.save(self.state_file)
        latest = parse_time(state.comments_since)
        try:
            for comment in self.github.comments_since(latest - COMMENTS_OVERLAP):
                key, updated = str(comment["id"]), parse_time(comment["updated_at"])
                if key in state.comments_seen or updated < latest - COMMENTS_OVERLAP:
                    continue
                try:
                    self.answer_comment(comment, state)
                except GitHubError as error:
                    if key not in state.comments_seen and self.github.backing_off():
                        raise  # Not planned yet: try this comment again later.
                    self.github_failed(error)
                state.comments_seen[key] = comment["updated_at"]
                latest = max(latest, updated)
                if self.stopping:
                    break
        except GitHubError as error:
            self.github_failed(error)
        state.comments_since = format_time(latest)
        state.comments_seen = {
            key: updated
            for key, updated in state.comments_seen.items()
            if parse_time(updated) >= latest - 2 * COMMENTS_OVERLAP
        }
        state.save(self.state_file)

    def answer_comment(self, comment, state):
        # Ignore edited comments: others can edit the comment of an allowed user.
        if (
            "/pull/" not in comment["html_url"]
            or comment["created_at"] != comment["updated_at"]
        ):
            return
        requested = parse_plan_command(comment["body"] or "", self.github.slug)
        if requested is None:
            return
        user = (comment["user"] or {}).get("login", "")
        number = int(comment["issue_url"].rsplit("/", 1)[1])
        if user.lower() not in self.plan_users:
            log(f"Ignoring a plan request from {user} on pull request {number}")
            return
        log(f"Plan of pull request {number} requested by {user}")
        try:
            self.github.repo(f"/issues/comments/{comment['id']}/reactions", {"content": "eyes"})
        except GitHubError:
            if self.github.backing_off():
                raise

        pull = self.github.repo(f"/pulls/{number}")
        commit = pull["head"]["sha"]
        problem = self.plan_refusal(pull, requested)
        if problem:
            answer = f"⚠️ Not planned: {problem}"
        else:
            # Saved first: a plan that breaks the container is not repeated.
            state.comments_seen[str(comment["id"])] = comment["updated_at"]
            state.save(self.state_file)
            try:
                answer = f"✅ Plan for {commit}: {self.plan_commit(commit)}"
            except KacError as error:
                answer = f"❌ Plan for {commit} failed: {error}. See the container logs."
        log(answer)
        self.github.repo(f"/issues/{number}/comments", {"body": answer})

    def plan_refusal(self, pull, requested):
        commit = pull["head"]["sha"]
        if pull["state"] != "open":
            return "this pull request is closed."
        if pull["base"]["ref"] != self.branch:
            return f"this pull request does not target `{self.branch}`."
        # Anyone can push to their fork right after the review, and make a commit
        # with the same first characters. So a fork needs the full commit.
        head_repo = (pull["head"]["repo"] or {}).get("full_name", "")
        if head_repo.lower() != self.repository.lower() and len(requested) != 40:
            return (
                "this pull request comes from a fork. Review it, then comment "
                "`/plan` followed by the full 40-character commit that you reviewed."
            )
        if not commit.startswith(requested):
            return f"the latest commit is now {commit}. Review it, then ask again."
        return None

    # --- Commands. The caller holds the lock. ---

    def apply(self, commit, state):
        # Retries report only a changed result: GitHub accepts at most 1000
        # statuses per commit and context.
        first_try = state.failed != commit
        if first_try:
            self.post_status(commit, "pending", "Applying to Keycloak")
        log(f"Applying {commit}")
        try:
            self.checkout(self.checkout_dir, commit)
            self.init(self.checkout_dir)
            code, _ = self.tofu(self.checkout_dir, "apply", "-auto-approve")
            if code != 0:
                raise KacError("tofu apply failed")
        except KacError as error:
            log(f"ERROR: {error}")
            state.failed = commit
            state.retry_at = time.time() + self.retry_interval
            if first_try:
                state.unsent[commit] = ["failure", str(error)]
            state.save(self.state_file)
            if first_try:
                self.notify(
                    f"Keycloak apply failed for {commit[:12]}. See the container logs."
                )
            self.send_results(state)
            return False

        log(f"Applied {commit}")
        recovered = bool(state.failed)
        state.applied, state.failed, state.retry_at = commit, "", 0
        state.unsent[commit] = ["success", "Applied to Keycloak"]
        state.save(self.state_file)
        if recovered:
            self.notify(f"Keycloak apply works again ({commit[:12]}).")
        self.send_results(state)
        return True

    def tick(self):
        """One check of the branch and of the comments."""
        commit = self.remote_commit(self.branch)
        with self.lock():
            state = State.load(self.state_file)
            if commit == state.applied or (
                commit == state.failed and time.time() < state.retry_at
            ):
                self.send_results(state)
            else:
                self.apply(commit, state)
            self.answer_comments(state)

    def watch(self):
        def stop(*_):
            self.stopping = True

        # A tofu run is left to finish: only this process is signaled.
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        log(f"Watching {self.branch} of {self.repo_url} every {self.poll_interval}s")
        reached_at, alerted = time.monotonic(), False
        while not self.stopping:
            try:
                self.tick()
                reached_at, alerted = time.monotonic(), False
            except KacError as error:
                log(f"WARNING: cannot check {self.branch}: {error}")
                if not alerted and time.monotonic() - reached_at > UNREACHABLE_ALERT_AFTER:
                    alerted = True
                    self.notify("janus-kac cannot reach the Git repository.")
            wake_at = time.monotonic() + self.poll_interval
            while not self.stopping and time.monotonic() < wake_at:
                time.sleep(0.5)
        log("Stopping")
        return 0

    def apply_now(self):
        with self.lock():
            commit = self.remote_commit(self.branch)
            return 0 if self.apply(commit, State.load(self.state_file)) else 1

    def plan(self, branch=None):
        with self.lock():
            log(f"Plan: {self.plan_commit(self.remote_commit(branch or self.branch))}")
            return 0

    def drift(self):
        with self.lock():
            self.checkout(self.checkout_dir, self.remote_commit(self.branch))
            self.init(self.checkout_dir)
            code, _ = self.tofu(
                self.checkout_dir, "plan", "-refresh-only", "-detailed-exitcode"
            )
        if code == 0:
            log("No drift")
        elif code == 2:
            self.notify(
                "Keycloak drift detected: live Keycloak differs from the OpenTofu state."
            )
        else:
            self.notify("Keycloak drift check failed. See the command output.")
        return code


def main():
    parser = argparse.ArgumentParser(prog="kac")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("watch", help="apply each new commit (default)")
    commands.add_parser("apply", help="apply once, now")
    plan = commands.add_parser("plan", help="plan without applying")
    plan.add_argument("branch", nargs="?")
    commands.add_parser("drift", help="compare live Keycloak with the state")
    args = parser.parse_args()

    try:
        env = dict(os.environ)
        for name in ("REPO_URL", "GITHUB_REPOSITORY"):
            if not env.get(name):
                raise KacError(f"{name} is not set")
        kac = Kac(
            env,
            load_secrets(Path(env.get("SECRETS_FILE", "/run/secrets/kac_env"))),
            read_secret_file(Path(env.get("PRIVATE_KEY_FILE", "/run/secrets/github_app_key"))),
        )
        if args.command == "apply":
            return kac.apply_now()
        if args.command == "plan":
            return kac.plan(args.branch)
        if args.command == "drift":
            return kac.drift()
        return kac.watch()
    except KacError as error:
        log(f"ERROR: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
