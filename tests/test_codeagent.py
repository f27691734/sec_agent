import io
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from fastapi.testclient import TestClient

from backend import main, review
from backend.codeagent import CodeAgent
from backend.skill import ReviewError
from ca_bridge import cli, server


class Protocol(unittest.TestCase):
    def test_long_stream_record_and_answer(self):
        stream = cli.Stream()
        sid = str(uuid4())
        stream.feed(json.dumps(dict(type="system", subtype="init", session_id=sid, tools=[])))
        stream.feed(json.dumps(dict(type="assistant", message={"content": "x" * 524289})))
        answer = "a" * 16001
        stream.feed(json.dumps(dict(type="result", sessionId=sid, subtype="success", result=answer)))
        self.assertEqual(stream.finish(0)["answer"], answer)

    def test_fail_closed(self):
        for event, expected in [
            ({"type": "system", "subtype": "init", "tools": ["Read"]}, "tool_policy"),
            ({"type": "system", "subtype": "init"}, "tool_policy"),
            ({"type": "stream_event", "event": {"content_block": {"type": "tool_use"}}}, "tool_policy"),
            ({"type": "assistant", "message": {"content": [{"type": "tool_use"}]}}, "tool_policy"),
            ({"type": "user", "session_id": "invalid"}, "session_invalid"),
            ({"type": "result", "subtype": "success", "session_id": str(uuid4())}, "missing_init"),
        ]:
            with self.subTest(expected=expected), self.assertRaisesRegex(cli.Failure, expected):
                cli.Stream().feed(json.dumps(event))
        stream = cli.Stream(str(uuid4()))
        with self.assertRaisesRegex(cli.Failure, "session_mismatch"):
            stream.feed(json.dumps({"type": "system", "sessionId": str(uuid4())}))

    def test_usage_missing_and_no_final_result(self):
        stream = cli.Stream()
        identity = str(uuid4())
        stream.feed(json.dumps(dict(type="system", subtype="init", session_id=identity, tools=[])))
        with self.assertRaisesRegex(cli.Failure, "missing_result"):
            stream.finish(0)
        stream.feed(json.dumps(dict(type="result", subtype="success", sessionId=identity, result="ok")))
        self.assertIsNone(stream.finish(0)["metrics"]["usage"])


class CodeAgentFlow(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.bin = self.root / "codeagent"
        shutil.copyfile(Path(__file__).parent / "fixtures/codeagent.py", self.bin)
        self.bin.chmod(0o700)
        self.enterContext(patch.dict(os.environ, AUDIT_CODEAGENT_KEY="a"*40,
                                     AUDIT_CODEAGENT_BIN=str(self.bin), AUDIT_CONTROLS_FILE=""))
        self.enterContext(patch.object(review, "RUNTIME", "codeagent"))
        self.enterContext(patch.object(review, "WORKFLOW_MODE", "controls"))
        self.enterContext(patch.object(main, "DATA", self.root / "data"))
        cac = self.root / ".cac"
        cac.mkdir(mode=0o700)
        with self.assertRaisesRegex(cli.Failure, "empty"):
            cli.check_login(self.root)
        (cac / "synthetic").touch()
        cli.check_login(self.root)
        with patch.object(cli.os, "geteuid", return_value=10001), patch.object(cli, "check_login"):
            binary, info = cli.preflight()
        self.assertEqual(info, {"version": "1.2615.02.05", "partial": True})
        httpd = self.enterContext(server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler))
        self.bridge = httpd.bridge = server.Bridge(binary, info, os.environ["AUDIT_CODEAGENT_KEY"])
        os.environ["AUDIT_CODEAGENT_URL"] = f"http://127.0.0.1:{httpd.server_port}"
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": .05}, daemon=True).start()
        self.addCleanup(httpd.shutdown)

    def test_upload_resume_and_report_with_no_opencode(self):
        # The fixture emits a valid session ID. Model the associated log on disk.
        class FixtureActivity(server.SessionActivity):
            def bind(inner, sid):
                super().bind(sid)
                parent = self.root / ".cac/projects" / (sid + ".jsonl")
                if not parent.exists():
                    parent.parent.mkdir(exist_ok=True)
                    parent.write_text(json.dumps({"type": "assistant", "timestamp": 120, "message": {
                        "content": [{"type": "tool_use", "name": "Agent", "id": "private-id",
                                     "input": {"subagent_type": "Explore"}}]}}) + "\n" +
                        json.dumps({"type": "progress", "parentToolUseID": "private-id", "data": {
                            "type": "agent_progress", "agentId": "private-agent"}}) + "\n")
        self.enterContext(patch.object(server, "SessionActivity", lambda: FixtureActivity(self.root)))
        archive = io.BytesIO()
        with ZipFile(archive, "w") as package:
            package.writestr("sample.py", 'DOCUMENT = "CORRECTION_SAMPLE"')
        with TestClient(main.app) as client:
            self.assertTrue(client.get("/api/health").json()["codeagent"]["ready"])
            job = client.post("/api/audits?filename=demo.zip&mode=codeagent", content=archive.getvalue(),
                              headers={"Content-Type": "application/octet-stream"}).json()
            url = "/api/audits/" + job["id"]
            for _ in range(150):
                job = client.get(url).json()
                if job["status"] in {"completed", "partial", "failed"}:
                    break
                time.sleep(0.04)
            self.assertEqual(job["status"], "completed", job)
            self.assertGreater(job["run_elapsed_ms"], 0)
            self.assertEqual(job["agent_activity"]["distinct"], 1)
            self.assertEqual(job["agent_activity"]["parents"], 1)
            self.assertEqual(job["agent_activity"]["source"], "bridge")
            self.assertEqual(client.delete(url + "/activity").status_code, 409)
            report = job["report"]
            self.assertEqual(report["model"], "fixture/policy")
            self.assertEqual(report["skill"]["mode"], "planner-only")
            unit = report["units"][0]
            self.assertFalse(unit["skill_loaded"])
            self.assertEqual(len(unit["calls"]), 2)
            self.assertEqual(unit["calls"][0]["usage"], {"input_tokens": 8, "output_tokens": 3})
            self.assertIn("CodeAgent 文本模式", client.get(url + "/report").text)
            exported = client.get(url + "/report?format=json").text
            for private in ("session_id", "private-text", "CORRECTION_SAMPLE", "not-a-final-answer",
                            "private-id", "private-agent"):
                self.assertNotIn(private, exported)

    def test_policy_review_keeps_all_large_units_after_previous_budget(self):
        archive = io.BytesIO()
        with ZipFile(archive, "w") as package:
            for index in range(13):
                package.writestr(f"module_{index}.py", "VALUE = 42\n" * 9000)
        workspace = self.root / "job"
        workspace.mkdir()
        (workspace / "upload").write_bytes(archive.getvalue())
        report = review.review(workspace, "sample.zip", lambda stage: None)
        self.assertEqual(report["planned_units"], 13)
        self.assertEqual(report["completed_units"], 13)
        self.assertFalse(report["gaps"])

    def test_aggregate_stdout_can_cross_eight_mib(self):
        script = self.bin.read_text().replace(
            'if "WAIT_FOR_IDLE" in prompt:',
            'for i in range(9): emit(type="assistant", message={"content": "x" * 1048576})\n'
            'if "WAIT_FOR_IDLE" in prompt:',
        )
        self.bin.write_text(script)
        result = cli.invoke(str(self.bin), True, self.root, "ok", threading.Event(), lambda _: None)
        self.assertGreaterEqual(result["metrics"]["events"], 12)

    def test_confirm_export_and_recover_historical_report(self):
        package = io.BytesIO()
        with ZipFile(package, "w") as archive:
            archive.writestr("sample.py", 'NOTICE = "POLICY_SAMPLE"\n')
        with TestClient(main.app) as client:
            response = client.post("/api/audits?filename=sample.zip&mode=codeagent", content=package.getvalue(),
                                   headers={"Content-Type": "application/octet-stream"})
            self.assertEqual(response.status_code, 202)
            self.assertEqual(response.json()["status"], "queued")
            key = response.json()["id"]
            url = "/api/audits/" + key
            for _ in range(150):
                job = client.get(url).json()
                if job["status"] not in main.ACTIVE:
                    break
                time.sleep(0.04)
            self.assertEqual(job["status"], "completed", job)
            self.assertNotIn("POLICY_SAMPLE", client.get(url + "/report?format=json").text)
            self.assertEqual(client.get(url + "/report?format=zip").status_code, 404)
            totals = client.put(url + "/findings/0/confirmation", json={"confirmed": True}).json()["totals"]
            self.assertEqual((totals["files"], totals["lines"], totals["found"], totals["confirmed"]), (1, 1, 1, 1))
            self.assertNotIn("imports", totals)
            self.assertIn("已确认", client.get(url + "/report").text)
            with main.connection() as db, db:
                db.execute("UPDATE jobs SET mode=NULL WHERE id=?", (key,))
                db.execute("DELETE FROM codeagent_counts WHERE job_id=?", (key,))
        with TestClient(main.app) as client:
            self.assertEqual(client.get(url).json()["mode"], "codeagent")
            self.assertEqual(client.get("/api/dashboard").json(), totals)
            self.assertEqual(client.delete(url).status_code, 204)
            self.assertEqual(client.get("/api/dashboard").json()["found"], 0)
            self.assertFalse(list((main.DATA / "jobs").iterdir()))

    def test_no_implicit_fallback_or_deleting_active_task(self):
        url = "/api/audits?filename=sample.zip&mode=codeagent"
        opts = {"content": b"ignored", "headers": {"Content-Type": "application/octet-stream"}}
        with TestClient(main.app) as client:
            with patch.object(review, "RUNTIME", ""):
                self.assertEqual(client.post(url, **opts).status_code, 503)
            self.assertEqual(client.post(url + "&profile=standard", **opts).status_code, 422)
            self.assertEqual(client.get("/api/audits").json(), [])
            key = str(uuid4())
            with main.connection() as db, db:
                db.execute("""INSERT INTO jobs(id,name,mode,status,stage)
                              VALUES (?,'test.zip','codeagent','running','测试')""", (key,))
            self.assertEqual(client.delete("/api/audits/" + key).status_code, 409)
        with TestClient(main.app) as client:
            self.assertEqual(client.get("/api/audits/" + key).json()["status"], "failed")

    def test_configuration_and_process_guards(self):
        with patch.object(review, "WORKFLOW_MODE", "six-phase"):
            self.assertIn("仅支持", review.unavailable())
        with patch.dict(os.environ, AUDIT_CODEAGENT_KEY="b"*40):
            with self.assertRaisesRegex(ReviewError, "bridge_auth_required"):
                CodeAgent().health()
        with self.assertRaisesRegex(cli.Failure, "nonzero_exit"):
            cli.invoke(str(self.bin), False, self.root, "EXIT_NONZERO", threading.Event(), lambda _: None)
        with self.assertRaisesRegex(cli.Failure, "no_progress"):
            cli.invoke(str(self.bin), True, self.root, "WAIT_FOR_IDLE", threading.Event(),
                       lambda _: None, idle=0.35, timeout=3)

    def test_progress_busy_cancel(self):
        from concurrent.futures import ThreadPoolExecutor
        attempt = uuid4().hex
        body = {"attempt": attempt, "payload": {"question": "WAIT_FOR_IDLE", "controls": [{}],
                "response_schema": {}, "untrusted_source": {}}, "timeout": 5}
        client = CodeAgent()
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(client.request, "POST", "/invoke", body, 7)
            for _ in range(100):
                if attempt in self.bridge.active and self.bridge.active[attempt][1].get("events"):
                    break
                time.sleep(.02)
            stats = client.request("GET", "/progress/" + attempt)
            self.assertGreater(stats["events"], 0)
            with self.assertRaisesRegex(ReviewError, "codeagent_busy"):
                client.request("POST", "/invoke", body)
            # A distinct policy request must not share or cancel the first session.
            other = dict(body, attempt=uuid4().hex, payload=dict(body["payload"], question="a" * 130000))
            self.assertTrue(client.request("POST", "/invoke", other, 7)["reply"]["checks"])
            self.assertIn(attempt, self.bridge.active)
            client.request("POST", "/cancel/" + attempt)
            with self.assertRaisesRegex(ReviewError, "cancelled"):
                future.result(3)
