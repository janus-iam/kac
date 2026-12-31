#!/usr/bin/env python3
"""Applies the day-2 OpenTofu configuration from a Git branch.

  kac watch           apply each new commit of $BRANCH (default)
  kac apply           apply $BRANCH once, now
  kac plan [branch]   plan $BRANCH, or another branch, without applying
  kac drift           compare live Keycloak with the state

Standard library only: this runs next to Keycloak admin credentials.
"""

import argparse
import contextlib
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

REQUIRED_SECRETS = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "GITHUB_TOKEN",
    "TF_VAR_keycloak_url",
    "TF_VAR_automation_client_id",
    "TF_VAR_automation_client_secret",
    "TF_VAR_realm_viewer_username",
    "TF_VAR_realm_viewer_password",
    "TF_VAR_state_encryption_passphrase",
)
# Used by this program only, so not passed to git and tofu.
OWN_SECRETS = ("GITHUB_TOKEN", "DISCORD_WEBHOOK_URL")
STATUS_CONTEXT = "keycloak/apply"
UNREACHABLE_ALERT_AFTER = 10


class KacError(Exception):
    """An expected failure, reported without a traceback."""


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


def load_secrets(path):
    try:
        secrets = parse_secrets(path.read_text())
    except OSError as error:
        raise KacError(
            f"cannot read {path} (it must be readable by uid {os.getuid()}): {error.strerror}"
        ) from error
    missing = [name for name in REQUIRED_SECRETS if not secrets.get(name)]
    if missing:
        raise KacError(f"missing or empty in the secrets file: {', '.join(missing)}")
    return secrets


def post_json(url, payload, headers=None):
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "User-Agent": "janus-kac",
            **(headers or {}),
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        response.read()


@dataclass
class State:
    """What must survive a restart of the container."""

    applied: str = ""
    failed: str = ""
    retry_at: float = 0
    # Results that GitHub has not accepted yet: commit -> [state, description]
    unsent: dict = field(default_factory=dict)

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
    def __init__(self, env, secrets):
        self.repo_url = env["REPO_URL"]
        self.repository = env["GITHUB_REPOSITORY"]
        self.api_url = env.get("GITHUB_API_URL", "https://api.github.com")
        self.branch = env.get("BRANCH", "main")
        self.poll_interval = int(env.get("POLL_INTERVAL", "120"))
        self.retry_interval = int(env.get("RETRY_INTERVAL", "900"))
        self.work_dir = Path(env.get("WORK_DIR", "/work"))
        self.checkout_dir = self.work_dir / "repo"
        self.state_file = self.work_dir / "state.json"
        self.github_token = secrets["GITHUB_TOKEN"]
        self.discord_url = secrets.get("DISCORD_WEBHOOK_URL")
        self.child_env = {
            **env,
            **{k: v for k, v in secrets.items() if k not in OWN_SECRETS},
            "AWS_EC2_METADATA_DISABLED": "true",
            "GIT_TERMINAL_PROMPT": "0",
            "TF_INPUT": "0",
        }
        self.stopping = False
        self.status_alerted = False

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

    def tofu(self, *args):
        return subprocess.run(
            ["tofu", *args, "-no-color"], cwd=self.checkout_dir, env=self.child_env
        ).returncode

    def remote_commit(self, branch):
        ref = f"refs/heads/{branch}"
        output = self.git(
            "ls-remote", "--exit-code", self.repo_url, ref, stdout=subprocess.PIPE
        ).stdout
        return output.split()[0]

    def checkout(self, commit):
        directory = str(self.checkout_dir)
        if not (self.checkout_dir / ".git").is_dir():
            self.git("init", "-q", directory)
        self.git(
            "-C", directory, "fetch", "-q", "--depth", "1", self.repo_url, commit,
            timeout=300,
        )  # fmt: skip
        self.git("-C", directory, "checkout", "-q", "--force", "--detach", commit)
        self.git("-C", directory, "clean", "-qfd")
        if self.tofu("init", "-lockfile=readonly") != 0:
            raise KacError("tofu init failed")

    @contextlib.contextmanager
    def lock(self):
        """One run at a time, including those from "docker compose exec"."""
        with open(self.work_dir / "lock", "w") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            yield

    # --- Reporting. Never include tofu output: statuses are public. ---

    def notify(self, message):
        log(message)
        if not self.discord_url:
            return
        try:
            post_json(self.discord_url, {"username": "janus-kac", "content": message})
        except (OSError, ValueError) as error:
            # Not the error text: it could contain the webhook URL.
            log(f"WARNING: could not send the Discord alert ({type(error).__name__})")

    def post_status(self, commit, state, description):
        try:
            post_json(
                f"{self.api_url}/repos/{self.repository}/statuses/{commit}",
                {
                    "state": state,
                    "description": description,
                    "context": STATUS_CONTEXT,
                },
                {
                    "Authorization": f"Bearer {self.github_token}",
                    "Accept": "application/vnd.github+json",
                },
            )
        except (OSError, ValueError) as error:
            reason = (
                f"HTTP {error.code}"
                if isinstance(error, urllib.error.HTTPError)
                else type(error).__name__
            )
            log(f"WARNING: could not post '{state}' on {commit[:12]} ({reason})")
            return False
        return True

    def send_results(self, state):
        """Post the queued results. Those that GitHub refuses stay queued."""
        for commit, (result, description) in list(state.unsent.items()):
            if self.post_status(commit, result, description):
                del state.unsent[commit]
                state.save(self.state_file)
        if not state.unsent:
            self.status_alerted = False
        elif not self.status_alerted:
            self.status_alerted = True
            self.notify(
                "janus-kac cannot post commit statuses to GitHub. "
                "Check that GITHUB_TOKEN is valid and has not expired."
            )

    # --- Commands. The caller holds the lock. ---

    def apply(self, commit, state):
        # Retries report only a changed result: GitHub accepts at most 1000
        # statuses per commit and context.
        first_try = state.failed != commit
        if first_try:
            self.post_status(commit, "pending", "Applying to Keycloak")
        log(f"Applying {commit}")
        try:
            self.checkout(commit)
            if self.tofu("apply", "-auto-approve") != 0:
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
        """One check of the branch."""
        commit = self.remote_commit(self.branch)
        with self.lock():
            state = State.load(self.state_file)
            if commit == state.applied or (
                commit == state.failed and time.time() < state.retry_at
            ):
                self.send_results(state)
            else:
                self.apply(commit, state)

    def watch(self):
        def stop(*_):
            self.stopping = True

        # The current tofu run is left to finish: only this process is signaled.
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        log(f"Watching {self.branch} of {self.repo_url} every {self.poll_interval}s")
        unreachable = 0
        while not self.stopping:
            try:
                self.tick()
                unreachable = 0
            except KacError as error:
                unreachable += 1
                log(f"WARNING: cannot check {self.branch}: {error}")
                if unreachable == UNREACHABLE_ALERT_AFTER:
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
            self.checkout(self.remote_commit(branch or self.branch))
            return self.tofu("plan")

    def drift(self):
        with self.lock():
            self.checkout(self.remote_commit(self.branch))
            code = self.tofu("plan", "-refresh-only", "-detailed-exitcode")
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
        kac = Kac(env, load_secrets(Path(env.get("SECRETS_FILE", "/run/secrets/kac_env"))))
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
