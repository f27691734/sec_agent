import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient

from backend import main
from test_report_import import sample


def archive(entries):
    data = io.BytesIO()
    with ZipFile(data, "w") as bundle:
        for name, text in entries.items():
            bundle.writestr(name, text)
    return data.getvalue()


class ModeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(main, "DATA", self.root))
        self.client = self.enterContext(TestClient(main.app))

    def upload(self, files=None, **params):
        entries = {"demo/src/app.py": "private source text", "demo/pyproject.toml": ""} if files is None else files
        response = self.client.post("/api/audits", params={"filename": "demo.zip", **params},
                                    content=archive(entries), headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(list((self.root / "jobs").iterdir()), [])
        return response

    def test_two_modes_only(self):
        config = self.client.get("/api/health").json()
        self.assertEqual(config["modes"], ["audit", "threat"])
        self.assertEqual(config["audit_execution"], "manual")
        for bad in [{"mode": "controls"}, {"mode": "threat", "profile": "deep"}, {"profile": "other"},
                    {"scan_mode": "quick", "mode": "audit"}, {"mode": ["audit", "threat"]}]:
            with self.subTest(bad=bad):
                self.assertEqual(self.upload(**bad).status_code, 422)
        for files in [{}, {"../test.txt": "x"}, {"foo/.git/config": "x"}]:
            self.assertEqual(self.upload(files).status_code, 422)
        self.assertEqual(self.client.get("/api/audits").json(), [])

    def test_manual_phases_and_delivery(self):
        job = self.upload().json()
        self.assertEqual((job["mode"], job["scan_mode"], job["status"]), ("audit", "standard", "waiting"))
        self.assertIsNone(job["report"])
        url = "/api/audits/" + job["id"]
        self.assertEqual(self.client.get(url + "/report").status_code, 409)
        self.assertEqual(self.client.put(url + "/threat-model", json={"revision": 1, "content": "x"}).status_code, 409)
        for number in range(1, 7):
            reply = self.client.put(url + "/phase", params={"phase": number}).json()
            self.assertEqual((reply["phase"], reply["status"]), (number, "waiting"))
        self.assertEqual(self.client.put(url + "/phase?phase=7").status_code, 422)
        endpoint = "/api/audits/import?target=" + job["id"]
        data = sample()
        data["run-metadata.json"]["profile"] = "deep"
        self.assertEqual(self.client.post(endpoint, json=data).status_code, 409)
        self.assertEqual(self.client.get(url).json()["status"], "waiting")
        data["run-metadata.json"]["profile"] = "standard"
        result = self.client.post(endpoint, json=data)
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json()["id"], job["id"])
        self.assertEqual(result.json()["sha256"], job["sha256"])
        self.assertEqual(result.json()["status"], "completed")
        self.assertTrue(self.client.post(endpoint, json=data).json()["duplicate"])
        self.assertEqual(self.client.post(endpoint, json=[]).status_code, 409)
        self.assertEqual(self.client.put(url + "/phase?phase=1").status_code, 409)
        self.assertEqual(self.client.get(url + "/architecture").json()["content"], "项目结构")
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get("/api/dashboard").json()["found"], 0)
        with main.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM report_files").fetchone()[0], 0)

    def test_legacy_labels_and_independent_tasks(self):
        first = self.upload(scan_mode="quick").json()
        second = self.upload(mode="audit", profile="deep").json()
        self.assertEqual((first["scan_mode"], second["scan_mode"]), ("quick", "deep"))
        reply = self.client.post("/api/audits/import?target=" + first["id"], json=[])
        self.assertEqual(reply.json()["status"], "partial")
        self.assertIsNone(self.client.get("/api/audits/" + second["id"]).json()["report"])

    def test_model_workspace(self):
        job = self.upload(mode="threat").json()
        self.assertIsNone(job["scan_mode"])
        model = job["report"]
        self.assertIn("pyproject.toml", model["content"])
        self.assertNotIn("private source text", model["content"])
        for section in ["System", "Principals", "Assets", "Wanted", "Not wanted", "Validation", "Surfaces",
                        "Global invariants"]:
            self.assertIn("## " + section, model["content"])
        url = "/api/audits/" + job["id"]
        self.assertEqual(self.client.post("/api/audits/import?target=" + job["id"], json=[]).status_code, 409)
        self.assertEqual(self.client.put(url + "/phase?phase=3").status_code, 409)
        self.assertEqual(self.client.get(url + "/report?format=zip").status_code, 404)
        self.assertEqual(self.client.get(url + "/architecture").status_code, 404)

    def test_model_original_revision_and_download(self):
        job = self.upload({"demo/docs/security/threat-model.md": "# 原始",
                           "demo/test/threat-model.md": "ignore"}, scan_mode="threat").json()
        self.assertEqual(job["report"]["content"], "# 原始")
        url = "/api/audits/" + job["id"]
        change = {"content": "# 第一版", "revision": 1}
        result = self.client.put(url + "/threat-model", json=change).json()
        self.assertEqual(result["report"]["original"], "# 原始")
        self.assertEqual(result["report"]["revision"], 2)
        self.assertEqual(self.client.put(url + "/threat-model", json=change).status_code, 409)
        final = self.client.put(url + "/threat-model", json=dict(change, revision=2, final=True)).json()
        self.assertEqual(final["status"], "completed")
        self.assertEqual(self.client.get(url + "/report").text, "# 第一版")
        self.assertEqual(self.client.get("/api/dashboard").json()["found"], 0)

    def test_optional_retention(self):
        job = self.upload().json()
        with main.connection() as db, db:
            db.execute("UPDATE jobs SET created_at='2000-01-01'")
        with patch.object(main, "RETENTION_DAYS", 0):
            self.assertEqual(len(self.client.get("/api/audits").json()), 1)
            self.assertEqual(self.client.get("/api/audits/" + job["id"]).status_code, 200)

    def test_migration_hides_old_policy_jobs_and_retains_imports(self):
        imported = self.client.post("/api/audits/import", json=[]).json()
        with sqlite3.connect(self.root / "audits.sqlite3") as db:
            db.execute("UPDATE jobs SET mode=NULL, result_sha=NULL, sha256=result_sha")
            db.execute("INSERT INTO jobs(id,name,status,stage,scan_mode) VALUES('old','old','completed','x','threat')")
        with TestClient(main.app) as restarted:
            jobs = restarted.get("/api/audits").json()
            self.assertEqual([(j["id"], j["mode"]) for j in jobs], [(imported["id"], "audit")])
            self.assertTrue(restarted.post("/api/audits/import", json=[]).json()["duplicate"])
