import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy/codeagent/run.sh"


class SkillsDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir="work"))).resolve()

    def prepare(self, release, override=None, *, check=True):
        directory = self.home / release
        directory.mkdir(parents=True, exist_ok=True)
        script = directory / "run.sh"
        shutil.copyfile(SCRIPT, script)
        env = {"PATH": os.environ["PATH"]}
        if override is not None:
            env["SEC_AGENT_SKILLS_DIR"] = str(override)
        return subprocess.run(["bash", str(script), "skills-dir"], cwd=self.home,
                              text=True, capture_output=True, env=env, check=check)

    def test_release_update_reuses_operator_files_unchanged(self):
        expected = self.home / "skills"
        result = self.prepare("sec-agent-codeagent")
        self.assertEqual(result.stdout.strip(), str(expected))
        self.assertEqual(expected.stat().st_mode & 0o777, 0o700)
        self.assertEqual(list(expected.iterdir()), [])
        expected.chmod(0o750)
        owned = expected / "custom" / "SKILL.md"
        owned.parent.mkdir()
        owned.write_bytes(b"\xff\x00local")
        self.assertEqual(self.prepare("next release").stdout.strip(), str(expected))
        self.assertEqual(owned.read_bytes(), b"\xff\x00local")
        self.assertEqual(expected.stat().st_mode & 0o777, 0o750)

    def test_source_checkout_uses_repository_root(self):
        marker = self.home / "scripts/package-codeagent.sh"
        marker.parent.mkdir()
        marker.touch()
        self.assertEqual(self.prepare("deploy/codeagent").stdout.strip(), str(self.home / "skills"))

    def test_custom_directory_needs_no_docker_or_login(self):
        custom = self.home / "operator data" / "my skills"
        self.assertEqual(self.prepare("bundle", custom).stdout.strip(), str(custom))
        self.assertTrue(custom.is_dir())
        self.assertFalse((self.home / "skills").exists())

    def test_conflicts_fail_without_overwriting_anything(self):
        conflict = self.home / "skills"
        conflict.write_text("existing file")
        self.assertNotEqual(self.prepare("bundle", check=False).returncode, 0)
        self.assertEqual(conflict.read_text(), "existing file")
        self.assertNotEqual(self.prepare("bundle", "relative", check=False).returncode, 0)
        self.assertFalse((self.home / "relative").exists())
