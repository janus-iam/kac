"""Run with: python3 -m unittest discover deploy

Uses a real Git repository, a fake tofu and a fake GitHub API.
"""

import json
import os
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import kac

# Logs its arguments, and fails when the repository has a file named "fail-<command>".
FAKE_TOFU = """#!/bin/sh
echo "$1" >> "$TOFU_LOG"
env > "$TOFU_LOG.env"
[ ! -e "fail-$1" ]
"""


class FakeApi(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        code = self.server.code
        if code == 201:
            self.server.posts.append((self.path, body, self.headers))
        self.send_response(code)
        self.end_headers()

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
        self.api.posts, self.api.code = [], 201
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
        }
        self.secrets = {name: "x" for name in kac.REQUIRED_SECRETS}
        self.secrets["GITHUB_TOKEN"] = "t0ken"
        self.secrets["DISCORD_WEBHOOK_URL"] = f"{api_url}/discord"
        self.kac = kac.Kac(self.env, self.secrets)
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
            (self.source / name).touch()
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
        self.api.code = 201
        # A new instance, as after a restart of the container.
        kac.Kac(self.env, self.secrets).tick()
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

    def test_tofu_does_not_get_the_github_token(self):
        self.commit()
        self.kac.tick()
        env = Path(f"{self.tofu_log}.env").read_text()
        self.assertIn("TF_VAR_keycloak_url=x", env)
        self.assertNotIn("t0ken", env)
        self.assertNotIn("DISCORD", env)

    def test_secrets_are_literal(self):
        self.assertEqual(
            kac.parse_secrets("# note\nA=a$b\"c'd#e =f`\r\nB=\n"),
            {"A": "a$b\"c'd#e =f`", "B": ""},
        )

    def test_missing_secrets_are_named(self):
        path = self.kac.work_dir / "secrets"
        path.write_text("GITHUB_TOKEN=\n")
        with self.assertRaisesRegex(kac.KacError, "GITHUB_TOKEN"):
            kac.load_secrets(path)


if __name__ == "__main__":
    unittest.main()
