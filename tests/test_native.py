"""Exercise real CLI skill loading on synthetic text with a loopback model."""

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from backend import agent, review


class FixtureProvider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(request)
        messages = request["messages"]
        if not any(msg["role"] == "tool" for msg in messages):
            delta = {"role": "assistant", "tool_calls": [{
                "index": 0, "id": "load_one", "type": "function",
                "function": {"name": "skill", "arguments": '{"name":"security-audit"}'},
            }]}
            reason = "tool_calls"
        else:
            checks = [
                {"control_id": "LOG-MIN", "status": "NOT_APPLICABLE", "observation": "无个人信息。"},
                {"control_id": "AUDIT-TRACE", "status": "VIOLATION", "observation": "合成数据判定。",
                 "references": [{"path": "example.py", "line": 1, "quote": "release_label"}]},
            ]
            if "SC-ORG-10" in json.dumps(messages):
                checks = [
                    {"control_id": f"SC-ORG-{n:02}", "status": "NOT_APPLICABLE", "observation": "合成样例。"}
                    for n in range(1, 11)
                ]
            delta = {"role": "assistant", "content": json.dumps({"checks": checks})}
            reason = "stop"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for data, finish in [(delta, None), ({}, reason)]:
            chunk = {
                "id": "chatcmpl-test", "object": "chat.completion.chunk", "created": 1, "model": "fixture",
                "choices": [{"index": 0, "delta": data, "finish_reason": finish}],
            }
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


def fixture_config(port):
    return {"fixture": {
        "npm": "@ai-sdk/openai-compatible", "name": "Local fixture",
        "options": {"baseURL": f"http://127.0.0.1:{port}/v1", "apiKey": "fixture"},
        "models": {"fixture": {"name": "Fixture", "limit": {"context": 128000, "output": 4096}}},
    }}


@unittest.skipUnless(agent.executable(), "OpenCode CLI is required for the native test")
class NativeLoadingTests(unittest.TestCase):
    def setUp(self):
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), FixtureProvider))
        server.requests = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        root = self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="work"))).resolve()
        config = root / "provider.json"
        config.write_text(json.dumps(fixture_config(server.server_port)))
        self.server = server
        self.enterContext(patch.dict(
            os.environ, AUDIT_OPENCODE_PROVIDER_CONFIG=str(config), AUDIT_CONTROLS_FILE="",
            AUDIT_OPENCODE_MODEL="fixture/fixture", AUDIT_MODEL_KEY="fixture",
        ))

    def test_standards_rendered_by_real_cli(self):
        with ZipFile(self.root / "upload", "w") as package:
            package.writestr("example.ini", "API_TOKEN=do-not-forward")
        with patch.object(review, "WORKFLOW_MODE", "standards"):
            report = review.review(self.root, "case.zip", lambda _: None)
        self.assertTrue(report["units"][0]["skill_loaded"])
        self.assertEqual(report["standards"]["completed_checks"], 10)
        messages = json.dumps(self.server.requests[-1]["messages"], ensure_ascii=False)
        self.assertIn("SC-ORG-10", messages)
        self.assertNotIn("do-not-forward", messages)

    def test_real_skill_and_untrusted_source(self):
        root, server = self.root, self.server
        with ZipFile(root / "upload", "w") as archive:
            archive.writestr("example.py", 'release_label = "synthetic-data-237"\n')
            archive.writestr(".opencode/skills/security-audit/SKILL.md", "fake-skill-513")
        report = review.review(root, "example.zip", lambda _: None)
        self.assertEqual(report["completed_units"], 1)
        self.assertTrue(report["units"][0]["skill_loaded"])
        self.assertEqual(report["findings"][0]["control_id"], "AUDIT-TRACE")
        self.assertIn("NOT_APPLICABLE", report["status_counts"])
        request = server.requests[-1]
        self.assertEqual([t["function"]["name"] for t in request["tools"]], ["skill"])
        messages = json.dumps(request["messages"], ensure_ascii=False)
        self.assertIn("synthetic-data-237", messages)
        self.assertIn("变更单号", messages)
        self.assertIn("## Choose a workflow", messages)
        self.assertNotIn("fake-skill-513", messages)
