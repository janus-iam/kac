"""Run with: python3 -m unittest discover deploy

Needs PyJWT and cryptography. Uses a real Git repository, a fake tofu and a
fake GitHub API.
"""

import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import jwt
import kac
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

APP_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
APP_KEY_PEM = APP_KEY.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.TraditionalOpenSSL,
    serialization.NoEncryption(),
).decode()

# Logs its arguments, and fails when the repository has a file named "fail-<command>".
FAKE_TOFU = """#!/bin/sh
echo "$1" >> "$TOFU_LOG"
env > "$TOFU_LOG.env"
ls > "$TOFU_LOG.files"
[ "$1" != show ] || echo '{"resource_changes": [
  {"change": {"actions": ["create"]}}, {"change": {"actions": ["no-op"]}},
  {"change": {"actions": ["delete", "create"]}}]}'
[ ! -e "fail-$1" ]
"""


class FakeApi(BaseHTTPRequestHandler):
    def answer(self, code, body):
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        path = self.path.split("?")[0]
        if self.server.code:
            self.answer(self.server.code, {})
        elif path == "/app":
            claims = jwt.decode(
                self.headers["Authorization"].removeprefix("Bearer "),
                APP_KEY.public_key(),
                algorithms=["RS256"],
            )
            self.answer(200 if claims["iss"] == "42" else 401, {"slug": "Janus-Kac"})
        elif path == "/repos/acme/kac/installation":
            self.answer(200, {"id": 7})
        elif path == "/repos/acme/kac/issues/comments":
            self.answer(200, self.server.comments)
        elif path == "/repos/acme/kac/pulls/3":
            self.answer(200, self.server.pull)
        else:
            self.answer(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.server.code:
            self.answer(self.server.code, {})
        elif self.path == "/app/installations/7/access_tokens":
            self.server.logins += 1
            expires = datetime.now(timezone.utc) + timedelta(hours=1)
            self.answer(
                201, {"token": "t0ken", "expires_at": kac.format_time(expires)}
            )
        else:
            self.server.posts.append((self.path, body, self.headers))
            self.answer(201, {})

    def log_message(self, *_):
        pass


class KacTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.source, self.tofu_log = root / "source", root / "tofu.log"
        for name in ("source", "work", "bin"):
            (root / name).mkdir()
        (root / "bin/tofu").write_text(FAKE_TOFU)
        (root / "bin/tofu").chmod(0o755)

        self.api = HTTPServer(("127.0.0.1", 0), FakeApi)
        self.api.posts, self.api.comments, self.api.logins = [], [], 0
        self.api.code = None  # an error to answer everything with
        threading.Thread(target=self.api.serve_forever, args=(0.01,)).start()
        self.addCleanup(self.api.server_close)
        self.addCleanup(self.api.shutdown)

        self.git("init", "-q", "-b", "main")
        api_url = f"http://127.0.0.1:{self.api.server_port}"
        self.env = {
            "PATH": f"{root / 'bin'}:{os.environ['PATH']}",
            "TOFU_LOG": str(self.tofu_log),
            "REPO_URL": f"file://{self.source}",
            "GITHUB_REPOSITORY": "acme/kac",
            "GITHUB_API_URL": api_url,
            "WORK_DIR": str(root / "work"),
            "PLAN_USERS": "Alice, bob",
        }
        self.secrets = {name: "x" for name in kac.REQUIRED_SECRETS}
        self.secrets["GITHUB_APP_ID"] = "42"
        self.secrets["DISCORD_WEBHOOK_URL"] = f"{api_url}/discord"
        self.kac = kac.Kac(self.env, self.secrets, APP_KEY_PEM)
        kac_log, kac.log = kac.log, lambda message: None
        self.addCleanup(setattr, kac, "log", kac_log)

    def git(self, *args):
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        return subprocess.run(
            ["git", "-C", self.source, *identity, *args],
            check=True, stdout=subprocess.PIPE, text=True,
        ).stdout.strip()  # fmt: skip

    def commit(self, *files):
        self.git("rm", "-rfq", "--ignore-unmatch", ".")
        for name in files:
            (self.source / name).write_text("content\n")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "c")
        return self.git("rev-parse", "HEAD")

    def statuses(self):
        prefix = "/repos/acme/kac/statuses/"
        return [
            (path.removeprefix(prefix), body["state"])
            for path, body, _ in self.api.posts
            if path.startswith(prefix)
        ]

    def alerts(self):
        return [body["content"] for path, body, _ in self.api.posts if path == "/discord"]

    def runs(self, command):
        return self.tofu_log.read_text().split().count(command)

    def test_success_is_posted_once(self):
        commit = self.commit()
        self.kac.tick()
        self.kac.tick()
        self.assertEqual(self.statuses(), [(commit, "pending"), (commit, "success")])
        self.assertEqual(self.runs("apply"), 1)
        self.assertEqual(self.api.posts[0][2]["Authorization"], "Bearer t0ken")
        self.assertEqual(self.alerts(), [])

    def test_failure_waits_before_retrying_and_reports_once(self):
        commit = self.commit("fail-apply")
        self.kac.tick()
        self.kac.tick()
        self.assertEqual(self.runs("apply"), 1)
        self.kac.retry_interval = 0
        state = kac.State.load(self.kac.state_file)
        state.retry_at = 0
        state.save(self.kac.state_file)
        self.kac.tick()
        self.assertEqual(self.runs("apply"), 2)
        self.assertEqual(self.statuses(), [(commit, "pending"), (commit, "failure")])
        self.assertEqual(len(self.alerts()), 1)

    def test_fix_is_applied_without_waiting_for_the_retry(self):
        self.commit("fail-apply")
        self.kac.tick()
        fix = self.commit()
        self.kac.tick()
        self.assertEqual(self.statuses()[-1], (fix, "success"))
        self.assertIn("works again", self.alerts()[-1])

    def test_retry_that_succeeds_replaces_the_failure(self):
        commit = self.commit()
        kac.State(failed=commit).save(self.kac.state_file)
        self.kac.tick()
        self.assertEqual(self.statuses(), [(commit, "success")])

    def test_init_failure_is_reported(self):
        commit = self.commit("fail-init")
        self.kac.tick()
        self.assertEqual(self.statuses()[-1], (commit, "failure"))
        self.assertEqual(self.runs("apply"), 0)

    def test_result_is_sent_later_when_github_refuses_it(self):
        self.api.code = 401
        first = self.commit()
        self.kac.tick()
        second = self.commit()
        self.kac.tick()
        self.assertEqual(self.runs("apply"), 2)
        self.api.code = None
        # A new instance, as after a restart of the container.
        kac.Kac(self.env, self.secrets, APP_KEY_PEM).tick()
        self.assertEqual(self.statuses(), [(first, "success"), (second, "success")])
        self.assertEqual(self.runs("apply"), 2)

    def test_unreachable_repository(self):
        self.kac.repo_url = "file:///nonexistent"
        with self.assertRaises(kac.KacError):
            self.kac.tick()

    def test_plan_of_a_branch_does_not_apply_or_report(self):
        self.commit()
        self.git("branch", "feature")
        self.assertEqual(self.kac.plan("feature"), 0)
        self.assertEqual((self.runs("plan"), self.runs("apply")), (1, 0))
        self.assertEqual(self.api.posts, [])

    # --- "/plan" comments ---

    def open_pull(self, *files, fork=False):
        """Apply main, then open pull request 3 with these files."""
        self.commit("base")
        self.kac.tick()
        self.git("checkout", "-q", "-b", "feature")
        head = self.commit("base", *files)
        self.git("checkout", "-q", "main")
        self.api.pull = {
            "state": "open",
            "base": {"ref": "main"},
            "head": {
                "sha": head,
                "repo": {"full_name": "eve/kac" if fork else "acme/kac"},
            },
        }
        self.api.posts.clear()
        return head

    def comment(self, body, user="alice", edited=False, kind="pull"):
        now = datetime.now(timezone.utc)
        number = len(self.api.comments) + 1
        self.api.comments.append(
            {
                "id": number,
                "body": body,
                "user": {"login": user},
                "html_url": f"https://github.com/acme/kac/{kind}/3#issuecomment-{number}",
                "issue_url": "https://api.github.com/repos/acme/kac/issues/3",
                "created_at": kac.format_time(now - timedelta(seconds=60 * edited)),
                "updated_at": kac.format_time(now),
            }
        )

    def replies(self):
        return [
            body["body"]
            for path, body, _ in self.api.posts
            if path == "/repos/acme/kac/issues/3/comments"
        ]

    def test_plan_comment_is_answered_once(self):
        head = self.open_pull("new")
        self.comment("Looks good.\r\n/plan")
        self.kac.tick()
        self.kac.tick()
        kac.Kac(self.env, self.secrets, APP_KEY_PEM).tick()
        self.assertEqual(
            self.replies(), [f"✅ Plan for {head}: 2 to add, 0 to change, 1 to destroy"]
        )
        self.assertEqual((self.runs("plan"), self.runs("apply")), (1, 1))
        self.assertIn("/reactions", self.api.posts[0][0])
        self.assertFalse(self.kac.plan_dir.exists())

    def test_plan_includes_what_main_gained_since(self):
        self.open_pull("new")
        self.commit("base", "from-main")
        self.kac.tick()
        self.comment("@janus-kac plan")
        self.kac.tick()
        files = Path(f"{self.tofu_log}.files").read_text().split()
        self.assertLessEqual({"new", "from-main"}, set(files))

    def test_failed_plan_and_conflict_are_reported(self):
        self.open_pull("fail-plan")
        self.comment("/plan")
        self.kac.tick()
        self.assertIn("tofu plan failed", self.replies()[-1])
        (self.source / "fail-plan").write_text("different")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "c")
        self.comment("/plan")
        self.kac.tick()
        self.assertIn("conflicts with main", self.replies()[-1])

    def test_ignored_comments(self):
        self.open_pull("new")
        self.comment("/plan", user="eve")
        self.comment("/plan", edited=True)
        self.comment("/plan", kind="issues")
        self.comment("> /plan")
        self.comment("please /plan")
        self.kac.tick()
        self.assertEqual(self.api.posts, [])
        self.assertEqual(self.runs("plan"), 0)

    def test_fork_needs_the_full_reviewed_commit(self):
        head = self.open_pull("new", fork=True)
        self.comment("/plan")
        self.comment(f"/plan {head[:12]}")
        self.comment(f"/plan {'0' * 40}")
        self.kac.tick()
        self.assertEqual(self.runs("plan"), 0)
        self.assertTrue(all("Not planned" in reply for reply in self.replies()))
        self.assertEqual(len(self.replies()), 3)
        self.comment(f"/plan {head}")
        self.kac.tick()
        self.assertIn("✅", self.replies()[-1])

    def test_closed_or_retargeted_pull_request_is_refused(self):
        self.open_pull("new")
        self.api.pull["state"] = "closed"
        self.comment("/plan")
        self.kac.tick()
        self.api.pull.update(state="open", base={"ref": "other"})
        self.comment("/plan")
        self.kac.tick()
        self.assertEqual(self.runs("plan"), 0)
        self.assertEqual(len(self.replies()), 2)

    def test_plan_request_survives_a_github_outage(self):
        self.open_pull("new")
        self.comment("/plan")
        self.api.code = 503
        self.kac.tick()
        self.api.code = None
        self.kac.tick()
        self.assertEqual(self.replies(), [], "must wait before trying again")
        self.kac.github.retry_at = 0
        self.kac.tick()
        self.assertEqual(len(self.replies()), 1)

    def test_old_comments_are_left_alone_on_first_start(self):
        self.comment("/plan")
        old = kac.format_time(datetime.now(timezone.utc) - timedelta(hours=1))
        self.api.comments[0].update(created_at=old, updated_at=old)
        self.open_pull("new")
        self.kac.tick()
        self.assertEqual(self.runs("plan"), 0)

    def test_token_is_renewed_before_it_expires(self):
        self.commit()
        self.kac.tick()
        self.kac.tick()
        self.assertEqual(self.api.logins, 1)
        self.kac.github.token_expires = time.time() + 60
        self.kac.tick()
        self.assertEqual(self.api.logins, 2)

    def test_invalid_private_key_does_not_stop_applies(self):
        self.commit()
        kac.Kac(self.env, self.secrets, "not a key").tick()
        self.assertEqual(self.runs("apply"), 1)

    def test_slow_plan_is_interrupted(self):
        self.commit()
        (self.kac.work_dir.parent / "bin/tofu").write_text("#!/bin/sh\nexec sleep 30\n")
        with self.assertRaisesRegex(kac.KacError, "timed out"):
            self.kac.tofu(self.source, "plan", timeout=0.2)

    def test_tofu_does_not_get_the_github_credentials(self):
        self.commit()
        self.kac.tick()
        env = Path(f"{self.tofu_log}.env").read_text()
        self.assertIn("TF_VAR_keycloak_url=x", env)
        self.assertNotIn("GITHUB_APP", env)
        self.assertNotIn("PRIVATE KEY", env)
        self.assertNotIn("DISCORD", env)

    def test_secrets_are_literal(self):
        self.assertEqual(
            kac.parse_secrets("# note\nA=a$b\"c'd#e =f`\r\nB=\n"),
            {"A": "a$b\"c'd#e =f`", "B": ""},
        )

    def test_missing_secrets_are_named(self):
        path = self.kac.work_dir / "secrets"
        path.write_text("GITHUB_APP_ID=\n")
        with self.assertRaisesRegex(kac.KacError, "GITHUB_APP_ID"):
            kac.load_secrets(path)


if __name__ == "__main__":
    unittest.main()
