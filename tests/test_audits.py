import io
import json
import os
import tarfile
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from fastapi.testclient import TestClient

from backend import main, review, skill
from backend.archive import ArchiveError, safe_path, unpack
from backend.contracts import UnitReview


def source_archive():
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("project/app.py", 'def greet():\n    return "hello"\n')
    return buffer.getvalue()


class ArchiveTests(unittest.TestCase):
    def test_path_rules(self):
        self.assertEqual(safe_path("./project/app.py"), ("project", "app.py"))
        for path in ("/absolute.py", "pkg/../app.py", "pkg/.git/config"):
            with self.subTest(path=path), self.assertRaises(ArchiveError):
                safe_path(path)

    def test_tar_created_from_current_directory(self):
        with tempfile.TemporaryDirectory(dir="work") as directory:
            root = Path(directory)
            source = root / "test.tgz"
            with tarfile.open(source, "w:gz") as archive:
                folder = tarfile.TarInfo(".")
                folder.type = tarfile.DIRTYPE
                archive.addfile(folder)
                item = tarfile.TarInfo("./app.py")
                contents = b"print('hello')\n"
                item.size = len(contents)
                archive.addfile(item, io.BytesIO(contents))
            unpack(source, root / "unpacked", "test.tgz")
            self.assertEqual((root / "unpacked/app.py").read_bytes(), contents)


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(review, "WORKFLOW_MODE", "guidance"))

    def test_scan_mode_is_job_metadata_across_restarts(self):
        with (
            tempfile.TemporaryDirectory(dir="work") as directory,
            patch.object(main, "DATA", Path(directory).resolve()),
            patch.object(review, "unavailable", return_value=None),
            patch.object(review, "review", return_value={"gaps": [], "status_counts": {}}),
        ):
            # Start with a pre-upgrade database and an existing job.
            old_id = str(uuid4())
            with main.connection() as db, db:
                db.execute("""CREATE TABLE jobs (
                    id TEXT PRIMARY KEY, name TEXT, bytes INTEGER, sha256 TEXT, status TEXT,
                    stage TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, report TEXT, error TEXT
                )""")
                db.execute("INSERT INTO jobs(id, name, status) VALUES (?, 'old.zip', 'completed')", (old_id,))
            expected = {old_id: None}
            with TestClient(main.app) as client:
                for mode in ("deep", "standard", "quick", "threat"):
                    response = client.post("/api/audits", params={"filename": "app.zip", "scan_mode": mode},
                                           content=source_archive(), headers={"Content-Type": "application/octet-stream"})
                    self.assertEqual(response.status_code, 202, response.text)
                    self.assertEqual(response.json()["scan_mode"], mode)
                    expected[response.json()["id"]] = mode
            with TestClient(main.app) as client:
                rows = client.get("/api/audits").json()
                self.assertEqual({row["id"]: row["scan_mode"] for row in rows}, expected)
                for job_id, mode in expected.items():
                    path = f"/api/audits/{job_id}"
                    self.assertEqual(client.get(path).json()["scan_mode"], mode)
                    if mode:
                        self.assertEqual(client.get(path + "/report?format=json").json()["scan_mode"], mode)

    def test_invalid_scan_mode_cannot_create_job(self):
        with (
            tempfile.TemporaryDirectory(dir="work") as directory,
            patch.object(main, "DATA", Path(directory).resolve()),
            patch.object(review, "unavailable", return_value=None),
            TestClient(main.app) as client,
        ):
            for value in ("", "unknown", "quick&scan_mode=deep"):
                response = client.post("/api/audits?filename=test.zip&scan_mode=" + value,
                                       content=source_archive(), headers={"Content-Type": "application/octet-stream"})
                self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(client.get("/api/audits").json(), [])

    def test_upload_plan_report_and_cleanup(self):
        def model_stub(payload, timeout):
            files = json.loads(payload)["untrusted_source"]
            self.assertIn('return "hello"', files["project/app.py"])
            return UnitReview(checks=[{
                "control_id": "LOG-MIN", "status": "VIOLATION",
                "observation": "合成观察，用于测试报告格式。",
                "references": [{"path": "project/app.py", "line": 2, "quote": "return"}],
            }])

        with (
            tempfile.TemporaryDirectory(dir="work") as directory,
            patch.object(main, "DATA", Path(directory).resolve()),
            patch.dict(os.environ, AUDIT_CONTROLS_FILE=""),
            patch.object(review, "unavailable", return_value=None),
            patch.object(review, "OpenCode") as runtime,
            TestClient(main.app) as client,
        ):
            runtime.return_value.model = "local/fixture"
            runtime.return_value.check.side_effect = model_stub
            upload = client.post(
                "/api/audits?filename=app.zip",
                content=source_archive(),
                headers={"Content-Type": "application/octet-stream"},
            )
            self.assertEqual(upload.status_code, 202, upload.text)
            self.assertEqual(upload.json()["scan_mode"], "standard")
            url = "/api/audits/" + upload.json()["id"]
            for _ in range(80):
                status = client.get(url).json()
                if status["status"] in {"completed", "partial", "failed"}:
                    break
                time.sleep(0.05)
            self.assertEqual(status["status"], "completed", status)
            self.assertTrue(status["report"]["is_final"])
            self.assertEqual(status["report"]["pending_units"], 0)
            overview = client.get(url + "/architecture").json()["content"]
            self.assertIn("| project | 1 | 1 |", overview)
            self.assertIn("| py | 1 |", overview)
            self.assertNotIn("hello", overview)
            self.assertEqual(client.get(url + "/artifacts/project-structure.md").text, overview)
            self.assertEqual(status["report"]["findings"][0]["line"], 2)
            self.assertEqual(status["report"]["findings"][0]["review_status"], "pending_manual_review")
            self.assertEqual(runtime.return_value.check.call_count, 1)
            self.assertEqual(client.get("/api/audits").json()[0]["id"], status["id"])
            markdown = client.get(url + "/report")
            self.assertEqual(markdown.status_code, 200)
            self.assertNotIn("修复建议", markdown.text)
            self.assertIn("LOG-MIN", markdown.text)
            self.assertIn("行 SHA-256", markdown.text)
            self.assertIn("待人工确认", markdown.text)
            self.assertNotIn("阶段性结果", markdown.text)
            self.assertNotIn("quote", status["report"]["findings"][0]["references"][0])
            self.assertIn("attachment", markdown.headers["Content-Disposition"])
            self.assertEqual(client.get(url + "/report?format=json").json()["id"], status["id"])
            self.assertEqual(status["report"]["reviewed_lines"], 2)
            self.assertIn("已审代码行数：2", markdown.text)
            totals = {"files": 1, "lines": 2, "found": 1, "confirmed": 0, "files_without_lines": 0}
            self.assertEqual(client.get("/api/dashboard").json(), totals)
            confirm = url + "/findings/0/confirmation"
            self.assertEqual(client.put(confirm, json={"confirmed": "false"}).status_code, 422)
            for index in (-1, 1):
                self.assertEqual(client.put(url + f"/findings/{index}/confirmation",
                                            json={"confirmed": True}).status_code, 404)
            for decision in (True, True, False):
                totals["confirmed"] = int(decision)
                response = client.put(confirm, json={"confirmed": decision})
                self.assertEqual(response.json()["totals"], totals)
                self.assertEqual(client.get("/api/dashboard").json(), totals)
                self.assertEqual(client.get("/api/audits").json()[0]["confirmed"], totals["confirmed"])
                exported = client.get(url + "/report?format=json").json()["report"]
                self.assertEqual(exported["findings"][0]["review_status"],
                                 "confirmed" if decision else "pending_manual_review")
                self.assertIn("已确认为问题" if decision else "待人工确认", client.get(url + "/report").text)
        self.assertFalse(Path(directory).exists())

    def test_dashboard_migrates_once_and_outlasts_history(self):
        with (
            tempfile.TemporaryDirectory(dir="work") as directory,
            patch.object(main, "DATA", Path(directory).resolve()),
        ):
            ids = [str(uuid4()) for _ in range(32)]
            old_report = json.dumps({"reviewed": ["app.py"], "findings": [{}]})
            with TestClient(main.app), main.connection() as db, db:
                db.executemany(
                    "INSERT INTO jobs(id,name,status,stage,report) VALUES (?,'app.zip',?,'done',?)",
                    [(key, "completed", old_report) for key in ids] +
                    [(str(uuid4()), "failed", old_report),
                     (str(uuid4()), "partial", json.dumps({"is_final": False, "reviewed": ["ignored.py"]}))],
                )
            expected = {"files": 32, "lines": 0, "found": 32, "confirmed": 0, "files_without_lines": 32}
            path = f"/api/audits/{ids[0]}/findings/0/confirmation"
            with TestClient(main.app) as client:
                self.assertEqual(len(client.get("/api/audits").json()), 30)
                self.assertEqual(client.get("/api/dashboard").json(), expected)
                self.assertEqual(client.put(path, json={"confirmed": True}).status_code, 200)
            expected["confirmed"] = 1
            with TestClient(main.app) as client:
                self.assertEqual(client.get("/api/dashboard").json(), expected)
                with main.connection() as db, db:
                    db.execute("UPDATE jobs SET created_at=datetime('now','-9 days')")
                self.assertEqual(client.put(path, json={"confirmed": False}).status_code, 404)
                self.assertEqual(client.get("/api/audits").json(), [])
            with TestClient(main.app) as client:
                self.assertEqual(client.get("/api/dashboard").json(), expected)

    def test_dashboard_keeps_readable_legacy_results(self):
        with (
            tempfile.TemporaryDirectory(dir="work") as directory,
            patch.object(main, "DATA", Path(directory).resolve()),
        ):
            legacy = {"reviewed": ["a.py"], "findings": [], "six_phase_findings": [{"title": "示例"}]}
            with TestClient(main.app), main.connection() as db, db:
                db.executemany(
                    "INSERT INTO jobs(id,name,status,stage,report) VALUES (?,'app.zip','completed','done',?)",
                    [(str(uuid4()), "{"), (str(uuid4()), json.dumps(legacy))],
                )
            with self.assertLogs("backend.dashboard", level="WARNING"), TestClient(main.app) as client:
                self.assertEqual(client.get("/api/dashboard").json(),
                                 {"files": 1, "lines": 0, "found": 1, "confirmed": 0, "files_without_lines": 1})

    def test_interim_results_available_while_next_unit_is_running(self):
        archive = io.BytesIO()
        with ZipFile(archive, "w") as package:
            for i in range(9):
                package.writestr(f"file{i}.py", "LABEL = 'synthetic'\n")
        second_started = threading.Event()
        resume = threading.Event()

        def model_stub(payload, timeout):
            if runtime.return_value.check.call_count == 2:
                second_started.set()
                if not resume.wait(10):
                    raise TimeoutError
                raise review.ReviewError("模拟单元超时")
            path = next(iter(json.loads(payload)["untrusted_source"]))
            return UnitReview(checks=[{
                "control_id": "LOG-MIN", "status": "VIOLATION", "observation": "合成结果",
                "references": [{"path": path, "line": 1, "quote": "LABEL"}],
            }])

        with (
            tempfile.TemporaryDirectory(dir="work") as directory,
            patch.object(main, "DATA", Path(directory).resolve()),
            patch.dict(os.environ, AUDIT_CONTROLS_FILE=""),
            patch.object(review, "unavailable", return_value=None),
            patch.object(review, "OpenCode") as runtime,
            TestClient(main.app) as client,
        ):
            runtime.return_value.model = "local/fixture"
            runtime.return_value.check.side_effect = model_stub
            upload = client.post(
                "/api/audits?filename=sample.zip", content=archive.getvalue(),
                headers={"Content-Type": "application/octet-stream"},
            )
            url = "/api/audits/" + upload.json()["id"]
            try:
                self.assertTrue(second_started.wait(10))
                self.assertEqual(client.get("/api/dashboard").json()["found"], 0)
                self.assertEqual(client.put(url + "/findings/0/confirmation", json={"confirmed": True}).status_code, 409)
                job = client.get(url).json()
                self.assertEqual(job["status"], "running")
                report = job["report"]
                self.assertFalse(report["is_final"])
                self.assertEqual(report["planned_files"], 9)
                self.assertEqual(report["pending_units"], 1)
                self.assertEqual(report["completed_units"], 1)
                self.assertEqual(len(report["findings"]), 1)
                self.assertEqual(report["findings"][0]["unit_id"], report["units"][0]["id"])
                self.assertIn("阶段性结果", client.get(url + "/report").text)
                self.assertEqual(client.get(url + "/report?format=json").json(), job)
            finally:
                resume.set()
            for _ in range(80):
                result = client.get(url).json()
                if result["status"] != "running":
                    break
                time.sleep(0.05)
            self.assertEqual(result["status"], "partial")
            self.assertTrue(result["report"]["is_final"])
            self.assertEqual(result["report"]["pending_units"], 0)
            self.assertEqual(result["report"]["findings"], report["findings"])
            self.assertIn("仅部分覆盖", client.get(url + "/report").text)
            self.assertEqual(client.get("/api/dashboard").json(),
                             {"files": 8, "lines": 8, "found": 1, "confirmed": 0, "files_without_lines": 0})

    def test_restart_preserves_interrupted_report(self):
        with (
            tempfile.TemporaryDirectory(dir="work") as directory,
            patch.object(main, "DATA", Path(directory).resolve()),
        ):
            snapshot = {"is_final": False, "pending_units": 2}
            with TestClient(main.app), main.connection() as db, db:
                db.execute(
                    "INSERT INTO jobs(id, name, status, stage, report) VALUES (?,?,?,?,?)",
                    ("previous", "app.zip", "running", "处理中", json.dumps(snapshot)),
                )
            with TestClient(main.app):
                job = main.get_job("previous")
                self.assertEqual(job["status"], "failed")
                self.assertEqual(job["report"], snapshot)

    def test_unconfigured_adapter(self):
        with (
            tempfile.TemporaryDirectory(dir="work") as directory,
            patch.object(main, "DATA", Path(directory).resolve()),
            patch.object(review, "unavailable", return_value="未配置模型"),
            TestClient(main.app) as client,
        ):
            self.assertFalse(client.get("/api/health").json()["ready"])
            self.assertEqual(client.post("/api/audits?filename=app.zip", content=b"x").status_code, 503)

    def test_task_preserves_the_complete_pinned_skill(self):
        def contents(root):
            return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}

        original = contents(skill.SKILL)
        self.assertIn(Path("SKILL.md"), original)
        for engine, mode, adapter in (("codeagent", "controls", "CodeAgent"),
                                      ("opencode", "guidance", "OpenCode")):
            with (
                self.subTest(engine=engine),
                tempfile.TemporaryDirectory(dir="work") as directory,
                patch.dict(os.environ, AUDIT_CONTROLS_FILE=""),
                patch.object(review, "RUNTIME", engine),
                patch.object(review, "WORKFLOW_MODE", mode),
                patch.object(review, adapter) as client,
                patch("backend.sixphase.review") as native,
            ):
                root = Path(directory).resolve()
                (root / "upload").write_bytes(source_archive())
                client.return_value.model = "fixture"
                client.return_value.calls = []
                client.return_value.check.return_value = UnitReview(checks=[{
                    "control_id": "LOG-MIN", "status": "NOT_APPLICABLE", "observation": "无日志。"
                }])
                result = review.review(root, "sample.zip", lambda _: None)
                self.assertEqual(result["completed_units"], 1)
                self.assertEqual(contents(root / "agent" / skill.SKILL_TARGET), original)
                self.assertEqual(contents(skill.SKILL), original)
                native.assert_not_called()

    def test_native_request_does_not_start_a_job(self):
        with (
            tempfile.TemporaryDirectory(dir="work") as directory,
            patch.object(main, "DATA", Path(directory).resolve()),
            patch.object(review, "WORKFLOW_MODE", "six-phase"),
            patch("backend.sixphase.review") as native,
            patch.object(review, "OpenCode") as agent,
            TestClient(main.app) as client,
        ):
            self.assertFalse(client.get("/api/health").json()["ready"])
            upload = client.post("/api/audits?filename=sample.zip", content=source_archive(),
                                 headers={"Content-Type": "application/octet-stream"})
            self.assertEqual(upload.status_code, 503)
            self.assertEqual(client.get("/api/audits").json(), [])
            with self.assertRaises(review.ReviewError):
                review.review(main.DATA, "sample.zip", lambda _: None)
            native.assert_not_called()
            agent.assert_not_called()

    def test_retained_artifact_downloads_without_native_runner(self):
        from backend.sixphase import ARTIFACTS
        report = {
            "gaps": [], "status_counts": {}, "run_status": "complete",
            "artifacts": {name: "# Native report" if name.endswith(".md") else "[]" for name in ARTIFACTS},
        }
        with (
            tempfile.TemporaryDirectory(dir="work") as directory,
            patch.object(main, "DATA", Path(directory).resolve()),
            TestClient(main.app) as client,
        ):
            job_id = str(uuid4())
            with main.connection() as db, db:
                db.execute("INSERT INTO jobs (id,name,bytes,status,stage,report) VALUES (?,?,?,?,?,?)",
                           (job_id, "sample.zip", 5, "completed", "done", json.dumps(report)))
            url = "/api/audits/" + job_id
            self.assertEqual(client.get(url + "/report").text, "# Native report")
            self.assertIn("artifacts", client.get(url + "/report?format=json").json()["report"])
            for filename in ARTIFACTS:
                self.assertEqual(client.get(url + "/artifacts/" + filename).status_code, 200)
            self.assertEqual(client.get(url + "/artifacts/secret.env").status_code, 404)
            self.assertFalse((main.DATA / "jobs" / job_id).exists())


if __name__ == "__main__":
    unittest.main()
