import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import main, review
from backend.login import PREFIX
from ca_bridge import cli, server
from ca_bridge.login import BrowserLogin, allowed_hosts, trusted_url
from scripts.release_image import release_tag

LOCAL = "http://127.0.0.1:8089"
HEADERS = {"Origin": LOCAL, "X-Sec-Agent": "login"}
LINK = "https://login.example.org/authorize?state=synthetic"
FAKE = r'''#!/usr/bin/env python3
import os, sys, time
from pathlib import Path
assert sys.argv[1:] == ["auth", "login"]
assert "AUDIT_CODEAGENT_KEY" not in os.environ
assert sys.stdin.read() == ""
home = Path.home()
print("private diagnostic, must not be exposed", flush=True)
print("\033[32mhttps://login.", end="", file=sys.stderr, flush=True)
time.sleep(0.03)
print("example.org/authorize?state=synthetic\033[0m", file=sys.stderr, flush=True)
while not (home / "finish").exists():
    time.sleep(.02)
sys.exit(int((home / "finish").read_text()))
'''


class LoginTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.binary = self.root / "codeagent"
        self.binary.write_text(FAKE)
        self.binary.chmod(0o700)
        self.cac = self.root / ".cac"
        self.cac.mkdir(mode=0o700)
        self.enterContext(patch.dict(os.environ, HOME=str(self.root), SEC_AGENT_WEB_ORIGIN="",
                                     SEC_AGENT_LOGIN_HOSTS="login.example.org", AUDIT_CODEAGENT_KEY="x"*40))
        self.enterContext(patch.object(review, "RUNTIME", "codeagent"))
        self.enterContext(patch.object(review, "WORKFLOW_MODE", "controls"))
        httpd = self.enterContext(server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler))
        self.bridge = httpd.bridge = server.Bridge(str(self.binary), {}, os.environ["AUDIT_CODEAGENT_KEY"])
        os.environ["AUDIT_CODEAGENT_URL"] = f"http://127.0.0.1:{httpd.server_port}"
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": .05}, daemon=True).start()
        self.addCleanup(httpd.shutdown)
        self.addCleanup(self.bridge.login.cancel.set)
        self.client = TestClient(main.app, base_url=LOCAL, headers=HEADERS)

    def tearDown(self):
        self.bridge.login.cancel.set()
        for _ in range(100):
            if not self.bridge.login.busy:
                break
            time.sleep(.02)
        self.assertFalse(self.bridge.login.busy)

    def call(self, action="status", client=None):
        result = (client or self.client).post(PREFIX + "/" + action)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertNotIn("private diagnostic", result.text)
        return result.json()

    def wait_for(self, state):
        for _ in range(120):
            result = self.call()
            if result["state"] == state:
                return result
            time.sleep(.025)
        self.fail(f"Expected {state}, got {result['state']}")

    def test_personal_login_is_single_flight_isolated_and_cleared(self):
        self.assertTrue(self.client.get("/api/health").json()["codeagent"]["browser_login"])
        self.assertEqual(self.call(), {"state": "idle"})
        start = self.client.post(PREFIX + "/start")
        self.assertIn("HttpOnly", start.headers["set-cookie"])
        self.assertIn("SameSite=strict", start.headers["set-cookie"])
        self.assertEqual(self.wait_for("waiting"), {"state": "waiting", "url": LINK})
        self.assertEqual(self.call("start")["url"], LINK)
        other = TestClient(main.app, base_url=LOCAL, headers=HEADERS)
        for action in ("start", "status", "cancel"):
            self.assertEqual(self.call(action, other), {"state": "busy"})
        self.assertNotIn(LINK, self.client.get("/api/health").text)
        (self.root / "finish").write_text("0")
        self.assertEqual(self.wait_for("completed"), {"state": "completed"})
        self.assertIsNone(self.bridge.login.url)

    def test_cancel_and_retry_with_nonzero_exit(self):
        self.call("start")
        self.wait_for("waiting")
        self.assertNotIn("url", self.call("cancel"))
        self.assertEqual(self.wait_for("cancelled"), {"state": "cancelled"})
        self.call("start")
        self.wait_for("waiting")
        (self.root / "finish").write_text("1")
        self.assertEqual(self.wait_for("failed"), {"state": "failed"})

    def test_expiry_and_untrusted(self):
        self.bridge.login.timeout = .4
        self.call("start")
        self.assertEqual(self.wait_for("expired"), {"state": "expired"})
        self.binary.write_text("#!/bin/sh\necho https://other.example.org/private\n")
        self.call("start")
        self.assertEqual(self.wait_for("untrusted"), {"state": "untrusted"})

    def test_peer_and_origin_checks(self):
        self.bridge.active["inflight"] = True
        self.assertEqual(self.call("start"), {"state": "busy"})
        other = TestClient(main.app, base_url=LOCAL)
        for headers in ({}, {"Origin": LOCAL}, {**HEADERS, "Origin": "http://wrong.example.org"}):
            self.assertEqual(other.post(PREFIX + "/start", headers=headers).status_code, 403)
        with patch.dict(os.environ, SEC_AGENT_WEB_ORIGIN="https://private.example.org"):
            self.assertEqual(self.client.post(PREFIX + "/start").status_code, 403)
            remote = TestClient(main.app, base_url=os.environ["SEC_AGENT_WEB_ORIGIN"])
            self.bridge.active.clear()
            result = remote.post(PREFIX + "/start", headers={
                "Origin": os.environ["SEC_AGENT_WEB_ORIGIN"], "X-Sec-Agent": "login"})
            self.assertIn("Secure", result.headers["set-cookie"])
            self.assertNotIn("url", self.call("cancel", TestClient(main.app,
                base_url=os.environ["SEC_AGENT_WEB_ORIGIN"], headers={
                    **HEADERS, "Origin": os.environ["SEC_AGENT_WEB_ORIGIN"]})))

    def test_empty_requires_explicit_opt_in_and_private_permissions(self):
        with self.assertRaises(cli.Failure):
            cli.check_login(self.root)
        cli.check_login(self.root, allow_empty=True)
        self.cac.chmod(0o755)
        with self.assertRaises(cli.Failure):
            cli.check_login(self.root, allow_empty=True)
        with patch.dict(os.environ, SEC_AGENT_LOGIN_HOSTS=""):
            disabled = BrowserLogin(str(self.binary), threading.Lock())
            self.assertEqual(disabled.action("start", "test", {}), {"state": "disabled"})
        (self.cac / ".credentials.json").touch()
        self.assertEqual(BrowserLogin(str(self.binary), threading.Lock()).state, "previous")

    def test_allowlist_and_release_tag(self):
        hosts = allowed_hosts("Login.Example.org, second.example.org:8443")
        self.assertTrue(trusted_url(LINK, hosts))
        self.assertTrue(trusted_url("https://second.example.org:8443/authorize", hosts))
        for url in ["http://login.example.org/", "https://login.example.org.evil/",
                    "https://user@login.example.org/", LINK + "&access_token=secret",
                    LINK + "&redirect_uri=http%3A%2F%2Flocalhost%3A8000", LINK + "#id_token=secret"]:
            self.assertFalse(trusted_url(url, hosts))
        for value in ("*.example.org", "https://login.example.org", "login.example.org:99999", "localhost"):
            with self.assertRaises(ValueError):
                allowed_hosts(value)
        self.assertEqual(release_tag("registry.example.org/team/agent-base", "1.0.0-rc.1"),
                         "registry.example.org/team/agent-base:sec-agent-v1.0.0-rc.1")
        with self.assertRaises(ValueError):
            release_tag("https://registry.example.org/harbor/projects/21", "1.0.0")
        with self.assertRaises(ValueError):
            release_tag("registry.example.org/team/agent-base", "latest")
