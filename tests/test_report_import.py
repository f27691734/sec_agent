import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import main


def sample():
    location = {"file": "src/summary.py", "line": 12, "description": "汇总条目"}
    shared = {"description": "示例记录", "trace": [dict(location, kind="entrypoint", scope="summary")],
              "evidence": [location]}
    rating = {"score": "low", "reason": "影响示例数据"}
    findings = [
        dict(shared, verdict="needs_validation", fingerprint="summary:1", title="数据来源待确认",
             claimed_root_cause="未提供来源", blockers=["缺少运行配置"]),
        dict(shared, verdict="static_confirmed", fingerprint="summary:2", title="汇总数量不一致",
             root_cause="重复累计", intended_behavior="计数唯一", conditions=[],
             severity={"likelihood": rating, "impact": rating, "overall_severity": "low"},
             confidence={"score": "high", "reason": "可见汇总逻辑"}),
        dict(shared, verdict="rejected", fingerprint="summary:3", title="未使用列",
             claimed_root_cause="字段冗余", reason="归档时使用"),
    ]
    rules = [f"SC-ORG-{i:02}" for i in range(1, 11)]
    checks = {key: {"status": "pass", "basis": "示例", "deviations": [], "missing": []} for key in rules}
    checks[rules[0]].update(status="fail", deviations=[{"line": 12, "fact": "缺少记录"}], missing=["归档时机"])
    checks[rules[1]].update(status="uncertain", missing=["未提供约束"])
    ledger = {"starting_paths": ["src/summary.py"], "reviewed_paths": ["src/summary.py"], "unresolved": []}
    return {
        "findings.json": findings,
        "run-metadata.json": {"repo": "demo/summary", "profile": "standard", "run_id": "sample",
                              "source_ref": {"commit": "abc"}, "scope_paths": [], "run_status": "complete"},
        "coverage-ledger.json": [dict(ledger, coverage_id="c1", status="covered"),
                                 dict(ledger, coverage_id="c2", status="candidate")],
        "standards-results.jsonl": [
            {"policy_sha256": "1" * 64, "scope": [], "rules": rules},
            {"path": "src/summary.py", "sha256": "2" * 64, "start": 1, "end": 400,
             "agent_id": "a1", "verified_by": "a2", "checks": checks},
            {"path": "empty.txt", "sha256": "3" * 64, "empty": True},
            {"path": "logo", "sha256": "4" * 64, "classification": "contains-nul", "non_text_reason": "图片"},
        ],
        "REPORT.md": "# 原始报告\r\n", "FINDINGS-DETAIL.md": "详情", "NEEDS-VALIDATION.md": "待验证",
        "architecture.md": "项目结构",
    }


def originals(data):
    def encode(value):
        return json.dumps(value, ensure_ascii=False)
    return {
        key: (value if key.endswith(".md") else
              "\n".join(map(encode, value)) if key.endswith(".jsonl") else encode(value)).encode()
        for key, value in data.items()
    }


def package(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, data in files.items():
            bundle.writestr(name, data)
    return buffer.getvalue()


class ImportTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(main, "DATA", Path(root).resolve()))
        self.client = self.enterContext(TestClient(main.app))

    def upload(self, data):
        return self.client.post("/api/audits/import", content=data, headers={"Content-Type": "application/zip"})

    def test_zip_roundtrip_confirm_deduplicate_and_cleanup(self):
        files = originals(sample())
        response = self.upload(package({**{"run/" + k: v for k, v in files.items()}, "run/extra.txt": "ignored"}))
        self.assertEqual(response.status_code, 201, response.text)
        job = response.json()
        self.assertEqual((job["status"], job["scan_mode"], job["name"]), ("completed", "standard", "summary"))
        report = job["report"]
        self.assertEqual(report["summary"]["severity"]["low"], 1)
        self.assertEqual(report["summary"]["deviations"], 1)
        self.assertEqual(report["coverage"]["reviewed_files"], 1)
        self.assertEqual(report["reviewed"], ["src/summary.py"])
        standards = report["standards"]
        self.assertEqual((standards["empty"], standards["non_text"], standards["completed_checks"]), (1, 1, 10))
        self.assertEqual((standards["fail"], standards["uncertain"], len(standards["issues"])), (1, 1, 2))
        self.assertEqual(standards["by_rule"]["SC-ORG-01"]["fail"], 1)
        base = "/api/audits/" + job["id"]
        self.assertEqual(self.client.get(base).json()["report"], report)
        self.assertEqual(self.client.put(base + "/findings/2/confirmation", json={"confirmed": True}).status_code, 409)
        confirm = base + "/findings/1/confirmation"
        totals = self.client.put(confirm, json={"confirmed": True}).json()["totals"]
        self.assertEqual(totals, {"found": 2, "confirmed": 1, "files": 1, "lines": 400, "files_without_lines": 0,
                                "imports": {"reports": 1, "with_standards": 1, "static_confirmed": 1,
                                            "needs_validation": 1, "rejected": 1, "deviations": 1}})
        again = self.client.post("/api/audits/import", json={k: v.decode() for k, v in files.items()})
        self.assertEqual(again.status_code, 200)
        self.assertTrue(again.json()["duplicate"])
        self.assertEqual(again.json()["id"], job["id"])
        self.assertEqual(self.client.get("/api/dashboard").json(), totals)
        self.assertEqual(self.client.get("/api/audits").json()[0]["source"], "sn0w1e_skill")
        md = self.client.get(base + "/report").text
        for token in ["人工确认：已确认", "缺少运行配置", "归档时使用", "src/summary.py:12", "归档时机", "400/400"]:
            self.assertIn(token, md)
        exported = self.client.get(base + "/report?format=json").json()["report"]
        self.assertEqual(exported["findings"][1]["review_status"], "confirmed")
        self.assertEqual(exported["summary"]["confirmed"], 1)
        with zipfile.ZipFile(io.BytesIO(self.client.get(base + "/report?format=zip").content)) as bundle:
            self.assertEqual({k: bundle.read(k) for k in bundle.namelist()}, files)
        for name, data in files.items():
            resp = self.client.get(base + "/artifacts/" + name)
            self.assertEqual(resp.content, data)
            self.assertIn("attachment", resp.headers["Content-Disposition"])
        self.assertEqual(self.client.get(base + "/artifacts/extra.txt").status_code, 404)
        totals = self.client.put(confirm, json={"confirmed": False}).json()["totals"]
        self.assertEqual(totals["confirmed"], 0)
        with main.connection() as db, db:
            db.execute("UPDATE jobs SET created_at='2000-01-01'")
        self.assertEqual(self.client.get(base + "/report?format=zip").status_code, 200)
        with patch.object(main, "RETENTION_DAYS", 7):
            self.assertEqual(self.client.get(base + "/report?format=zip").status_code, 404)
            self.assertEqual(self.client.get("/api/audits").json(), [])
        with main.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM report_files").fetchone()[0], 0)
        self.assertEqual(self.client.get("/api/dashboard").json(), totals)

    def test_findings_only_and_no_invented_severity(self):
        records = sample()["findings.json"]
        records[0]["title"] = "<b>test</b> ![link](x)"
        records[1]["severity"]["overall_severity"] = "informational"
        raw = json.dumps(records, ensure_ascii=False).encode()
        job = self.client.post("/api/audits/import", content=raw, headers={"Content-Type": "application/json"}).json()
        self.assertEqual(job["status"], "partial")
        self.assertIsNone(job["scan_mode"])
        self.assertIsNone(job["report"]["standards"])
        self.assertIsNone(job["report"]["reviewed_lines"])
        self.assertEqual(job["report"]["summary"]["severity"]["informational"], 1)
        self.assertNotIn("severity", job["report"]["findings"][0])
        base = "/api/audits/" + job["id"]
        self.assertNotIn("<b>", self.client.get(base + "/report").text)
        self.assertEqual(self.client.get(base + "/artifacts/findings.json").content, raw)
        self.assertEqual(self.client.get(base + "/artifacts/REPORT.md").status_code, 404)
        self.assertIsNone(self.client.get("/api/dashboard").json()["imports"]["deviations"])

    def test_partial_ranges_keep_known_deviations_and_do_not_double_count(self):
        data = sample()
        data["run-metadata.json"].update(profile="quick", run_status="incomplete", incomplete_reason="任务中断")
        data["coverage-ledger.json"][0].update(status="blocked", unresolved=["未确认状态"])
        rows = data["standards-results.jsonl"]
        rows.insert(2, dict(rows[1], start=401, end=419, verified_by=None, checks={
            "SC-ORG-02": {"status": "pending", "basis": "待复核", "deviations": [{"line": 410, "fact": "样例"}],
                          "missing": []}}))
        rows.append({"path": "unavailable", "gap": "未读取"})
        job = self.client.post("/api/audits/import", json=data).json()
        self.assertEqual(job["status"], "partial")
        self.assertIn("任务中断", job["report"]["partial_reasons"])
        s = job["report"]["standards"]
        self.assertEqual((s["lines"], s["completed_lines"], s["files"], s["completed_files"]), (419, 400, 1, 0))
        self.assertEqual((len(s["gaps"]), s["pending"], s["deviations"]), (2, 10, 2))
        totals = self.client.get("/api/dashboard").json()
        self.assertEqual((totals["files"], totals["lines"], totals["found"]), (0, 400, 2))

    def test_without_standards_ledger_counts_distinct_paths_only(self):
        data = sample()
        del data["standards-results.jsonl"]
        self.assertEqual(self.client.post("/api/audits/import", json=data).status_code, 201)
        self.assertEqual(self.client.get("/api/dashboard").json()["files_without_lines"], 1)

    def test_architecture_preview_is_scoped_and_preserves_large_original(self):
        for content, expected in [(None, 404), (" ", 404), ("a" * (256 * 1024 + 1), 200),
                                  ("\ufeff## 项目结构\n\n一", 200), ("## 项目结构\n\n二", 200)]:
            with self.subTest(expected=expected):
                data = {"findings.json": []}
                if content is not None:
                    data["architecture.md"] = content
                job = self.client.post("/api/audits/import", json=data).json()
                base = "/api/audits/" + job["id"]
                res = self.client.get(base + "/architecture")
                self.assertEqual(res.status_code, expected)
                if expected == 200:
                    self.assertEqual(res.json(), {"format": "markdown", "content": content.lstrip("\ufeff")})
                    self.assertEqual(res.headers["cache-control"], "no-store")
                if content is not None:
                    self.assertEqual(self.client.get(base + "/artifacts/architecture.md").content, content.encode())

    def test_independent_review_label_requires_distinct_author(self):
        for author, verified in [("a1", True), ("a2", False), (None, False)]:
            data = sample()
            row = data["standards-results.jsonl"][1]
            row["agent_id"] = author
            job = self.client.post("/api/audits/import", json=data).json()
            self.assertEqual(job["report"]["standards"]["issues"][0]["verified"], verified)
            self.assertEqual(job["status"], "completed" if verified else "partial")

    def test_large_report_dynamic_rules_and_large_blocks(self):
        data = sample()
        item = data["findings.json"][0]
        data["findings.json"] = [dict(item, fingerprint=f"case-{i}") for i in range(1001)]
        data["coverage-ledger.json"] = [
            {"coverage_id": str(n), "status": "covered", "reviewed_paths": ["a" * 500]}
            for n in range(10001)
        ]
        header, row = data["standards-results.jsonl"][:2]
        header["rules"] = ["ORG-EXTRA"]
        row.update(end=501, checks={"ORG-EXTRA": {
            "status": "pass", "basis": "a" * (1024**2 + 1), "deviations": [], "missing": []
        }})
        data["standards-results.jsonl"] = [header, row]
        files = originals(data)
        self.assertGreater(len(files["coverage-ledger.json"]), 5 * 1024**2)
        res = self.upload(package(files))
        self.assertEqual(res.status_code, 201)
        report = res.json()["report"]
        self.assertEqual(len(report["findings"]), 1001)
        self.assertEqual(report["coverage"]["units"], 10001)
        self.assertEqual(report["standards"]["completed_lines"], 501)
        self.assertEqual(report["standards"]["by_rule"]["ORG-EXTRA"]["pass"], 1)
        header["rules"].append("ORG-EXTRA")
        self.assertEqual(self.client.post("/api/audits/import", json={
            "findings.json": [], "standards-results.jsonl": [header],
        }).status_code, 422)

    def test_invalid_trace_and_severity(self):
        item = sample()["findings.json"][1]
        step = item["trace"][0]
        for record in [dict(item, trace=[dict(step, kind="propagation")]),
                       dict(item, trace=[step, dict(step, kind="propagation")]),
                       dict(item, severity=dict(item["severity"], overall_severity="critical"))]:
            self.assertEqual(self.client.post("/api/audits/import", json=[record]).status_code, 422)

    def test_invalid_results_rollback(self):
        records = sample()["findings.json"]
        header, row = sample()["standards-results.jsonl"][:2]
        for invalid in [{}, [records[0], records[0]], [dict(records[0], review_status="confirmed")],
                        [dict(records[0], blockers=["x", "x"])], [dict(records[1], trace=records[1]["trace"] * 2)],
                        [dict(records[1], severity="low")], [dict(records[2], reason=" ")],
                        {"findings.json": [], "standards-results.jsonl": [header, row, row]},
                        {"findings.json": [], "standards-results.jsonl": [header, dict(row, end=1)]},
                        {"findings.json": [], "coverage-ledger.json": [{"status": "planned"}]}]:
            with self.subTest(invalid=str(invalid)[:80]):
                self.assertEqual(self.client.post("/api/audits/import", json=invalid).status_code, 422)
        for invalid in [b"not zip", package({"../findings.json": "[]"}), package({"REPORT.md": "summary"}),
                        package({"findings.json": b"\xff"}), package({"findings.json": "[]", "b/REPORT.md": "x"}),
                        package({"findings.json": '[{"title":1,"title":2}]'})]:
            self.assertEqual(self.upload(invalid).status_code, 422)
        self.assertEqual(self.client.post("/api/audits/import", content=b"xyz").status_code, 415)
        with patch.object(main, "REPORT_LIMIT", 1):
            self.assertEqual(self.upload(b"xx").status_code, 413)
        self.assertEqual(self.client.get("/api/audits").json(), [])
        self.assertNotIn("imports", self.client.get("/api/dashboard").json())
