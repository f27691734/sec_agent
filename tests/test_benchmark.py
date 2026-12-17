import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.skill import ReviewError
from benchmark import __main__ as suite


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, AUDIT_CONTROLS_FILE=""))
        self.cases = suite.load_cases(suite.DEFAULT_CASES)

    def test_counts_separate_uncertainty_and_selection_from_wrong_verdicts(self):
        rows = [
            {"expected": e, "actual": a, "duration_ms": 1}
            for e, a in [
                ("COMPLIANT", "VIOLATION"), ("NOT_APPLICABLE", "VIOLATION"),
                ("VIOLATION", "COMPLIANT"), ("VIOLATION", "NOT_SELECTED"),
                ("VIOLATION", "INSUFFICIENT_EVIDENCE"), ("VIOLATION", "INVALID"),
                ("INSUFFICIENT_EVIDENCE", "INSUFFICIENT_EVIDENCE"),
            ]
        ]
        totals = suite.summarize(rows)
        self.assertEqual(totals["matched"], 1)
        self.assertEqual(totals["false_positives"], 2)
        self.assertEqual(totals["false_negatives"], 1)
        self.assertEqual(totals["insufficient_evidence"], 2)
        self.assertEqual(totals["not_selected"], 1)
        self.assertEqual(totals["invalid"], 1)

    def test_local_sample_routes_only_filename_and_source(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="work")))
        policy = root / "policy.json"
        policy.write_text(json.dumps([{
            "id": "DOC-01", "title": "文档记录", "signals": ["greeting"],
            "requirement": "记录文档编号", "severity": "low",
        }]))
        os.environ["AUDIT_CONTROLS_FILE"] = str(policy)
        path = root / "cases.json"
        path.write_text(json.dumps([{
            "case": "doc-not-selected", "control_id": "DOC-01", "expected": "NOT_APPLICABLE",
            "filename": "Demo.java", "source": "class Demo {}",
        }]))
        with patch.object(suite, "run_case") as run:
            run.return_value = {
                "model": "demo", "revision": "a", "controls_sha256": "b",
                "units": [{"control_ids": ["LOG-MIN"], "state": "completed", "checks": []}],
            }
            result = suite.evaluate(suite.load_cases(path))
        run.assert_called_once_with("Demo.java", "class Demo {}")
        self.assertEqual(result["by_control"]["DOC-01"]["not_selected"], 1)
        self.assertEqual(result["matched"], 0)
        self.assertNotIn("class Demo", json.dumps(result))

    def test_reject_changed_knowledge_during_run(self):
        with patch.object(suite, "run_case") as run:
            run.side_effect = [
                {"model": "demo", "revision": "a", "controls_sha256": digest,
                 "units": [{"control_ids": ["AUDIT-TRACE"], "state": "partial"}]}
                for digest in ["v1", "v2"]
            ]
            with self.assertRaisesRegex(ReviewError, "规范集发生变化"):
                suite.evaluate(self.cases[:2])
