import hashlib
import io
import json
import os
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import offline


class FrontendPushTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        dist = self.base / "dist"
        (dist / "assets").mkdir(parents=True)
        (dist / "index.html").write_text('<script src="/assets/new.js"></script>')
        (dist / "assets/new.js").write_text("new")
        self.enterContext(patch.object(offline, "WORK", self.base))
        self.enterContext(patch.object(offline, "build_frontend", return_value=dist))
        self.deps = self.enterContext(patch.object(offline, "dependencies", return_value={}))

    def test_push_sends_only_static_files_to_frontend_receiver(self):
        config = json.loads((offline.ROOT / "deploy.example.json").read_bytes())
        config.update(host="example.org", remote_dir="/srv/example")
        with (patch.object(offline, "settings", return_value=config),
              patch.object(offline, "pack", side_effect=AssertionError("full deployment")),
              patch("shutil.which", return_value="ssh"), patch("subprocess.run") as ssh):
            offline.push(upload_only=False, frontend_only=True)
        self.deps.assert_called_once_with("npm/")
        payload = ssh.call_args.kwargs["input"]
        command = shlex.split(ssh.call_args.args[0][-1])
        receiver = (offline.DEPLOY / "receive-frontend.sh").read_text(encoding="utf-8")
        self.assertEqual(command, ["bash", "-c", receiver, "sec-agent", "/srv/example",
                                   config["instance"], hashlib.sha256(payload).hexdigest()])
        with tarfile.open(fileobj=io.BytesIO(payload)) as archive:
            self.assertEqual(archive.getnames(), ["assets/new.js", "index.html"])

    @unittest.skipUnless(shutil.which("bash") and shutil.which("flock"), "Linux frontend receiver")
    def test_install_retries_and_recovery_while_web_is_running(self):
        live = self.base / offline.BUNDLE
        dist = live / "app/frontend/dist"
        (dist / "assets").mkdir(parents=True)
        (dist / "assets/old.js").write_text("old")
        (dist / "index.html").write_text("old homepage")
        (live / "run.sh").write_text("unchanged")
        manifest = live / "SHA256SUMS"
        manifest.write_bytes(subprocess.check_output(
            ["sha256sum", "./run.sh", "./app/frontend/dist/index.html", "./app/frontend/dist/assets/old.js"],
            cwd=live))
        original = manifest.read_bytes()
        docker = self.base / "docker"
        docker.write_text("""#!/bin/bash
set -eu
case "$1" in
  inspect) echo "true|$INSTANCE|bind|$PWD/app" ;;
  exec)
    [[ "$2 $3 $4" == "-i demo-web python" ]]
    sha256sum --check --quiet -
    exit "$VERIFY" ;;
  *) exit 99 ;;
esac
""")
        docker.chmod(0o700)
        payload = offline.frontend_archive()
        receiver = (offline.DEPLOY / "receive-frontend.sh").read_text(encoding="utf-8")

        def receive(data=payload, instance="demo", verify="0"):
            return subprocess.run(
                ["bash", "-c", receiver, "sec-agent", str(self.base), "demo", hashlib.sha256(payload).hexdigest()],
                input=data, capture_output=True, env=dict(os.environ, INSTANCE=instance, VERIFY=verify,
                                                        PATH=str(self.base) + os.pathsep + os.environ["PATH"]))

        for args in [dict(instance="other"), dict(data=payload[:-2]), dict(verify="1")]:
            result = receive(**args)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(manifest.read_bytes(), original)
            self.assertEqual((dist / "index.html").read_text(), "old homepage")
            self.assertFalse((dist / "assets/new.js").exists())
            self.assertFalse(list(live.glob(".frontend.*")))
        for _ in range(2):
            result = receive()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((dist / "assets/old.js").read_text(), "old")
            self.assertEqual((dist / "assets/new.js").read_text(), "new")
            self.assertIn("new.js", (dist / "index.html").read_text())
            self.assertEqual(len(manifest.read_bytes().splitlines()), 4)
            subprocess.run(["sha256sum", "--check", "--quiet", "SHA256SUMS"], cwd=live, check=True)
