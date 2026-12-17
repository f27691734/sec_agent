import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import offline


class OfflineTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_frontend_tarballs_match_the_lockfile(self):
        hashes = offline.dependencies()
        lock = json.loads((offline.ROOT / "frontend/package-lock.json").read_bytes())
        for key, pkg in lock["packages"].items():
            if not key or "x64" not in pkg.get("cpu", ["x64"]) or "musl" in key:
                continue
            if not {"linux", "win32"}.intersection(pkg.get("os", ["win32"])):
                continue
            name = "npm/" + pkg["resolved"].rsplit("/", 1)[-1]
            self.assertIn(name, hashes)
            algo, digest = pkg["integrity"].split("-", 1)
            self.assertEqual(hashlib.new(algo, (offline.OFFLINE / name).read_bytes()).digest(),
                             base64.b64decode(digest))

    def test_wheels_are_platform_specific(self):
        hashes = offline.dependencies()
        for windows in (True, False):
            output = self.folder / str(windows)
            offline.unpack_wheels(output, hashes, windows)
            self.assertTrue((output / "fastapi/__init__.py").is_file())
            self.assertEqual((output / "colorama").exists(), windows)
            self.assertEqual(bool(list(output.rglob("*.pyd"))), windows)
            self.assertEqual(bool(list(output.rglob("*.so"))), not windows)

    def test_config_omits_password_and_rejects_bad_host_or_path(self):
        path = self.folder / "deploy.local.json"
        with patch.object(offline, "CONFIG", path):
            with patch("builtins.input", side_effect=["example.org", "", "/srv/sec-agent"]):
                config = offline.settings()
            self.assertEqual(offline.settings(), config)
            self.assertNotIn("password", config)
            legacy = {k: v for k, v in config.items() if k not in ("codeagent", "login_dir")}
            path.write_text(json.dumps(legacy))
            self.assertEqual(offline.settings(), {**legacy, "codeagent": "auto", "login_dir": ""})
            for change in [dict(host="-oBad"), dict(remote_dir="/srv/../other"), dict(ssh_port=True),
                           dict(codeagent="unknown"), dict(login_dir="relative"), dict(login_dir="/srv/../secret"),
                           dict(web_port=0), dict(user="a;id"), dict(password="not-a-real-secret")]:
                path.write_text(json.dumps({**config, **change}))
                with self.assertRaises(ValueError):
                    offline.settings()

    @unittest.skipUnless(shutil.which("bash") and shutil.which("flock"), "Linux upload receiver")
    def test_upload_only_and_corrupt_stream(self):
        name = "sec-agent-codeagent-test.tar.gz"
        content = b"sample bytes"
        command = ["bash", str(offline.DEPLOY / "receive.sh"), str(self.folder), name,
                   hashlib.sha256(content).hexdigest(), "upload", "example", "demo", "8089", "127.0.0.1"]
        subprocess.run(command, check=True, input=content, capture_output=True)
        result = subprocess.run(command, input=b"truncated", capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.folder / "releases" / name).read_bytes(), content)
        self.assertFalse((self.folder / offline.BUNDLE).exists())
        self.assertEqual(list(self.folder.glob(".upload.*")), [])
