import json
import tempfile
import unittest
from urllib.parse import quote
from pathlib import Path

from backend.sixphase import ARTIFACTS, validate_outputs
from backend.skill import SKILL, ReviewError


class ArtifactValidationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="work"))).resolve()
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "example.py").write_text("VALUE = 1\n")
        self.output = self.root / "audit"
        self.output.mkdir()
        for key in ARTIFACTS:
            (self.output / key).write_text("# Incomplete\n" if key.endswith(".md") else "[]")
        self.metadata("incomplete", incomplete_reason="worker_unavailable")

    def metadata(self, status, **extra):
        (self.output / "run-metadata.json").write_text(json.dumps({"run_status": status, **extra}))

    def test_incomplete_artifacts_pass_original_validators(self):
        metadata, findings, ledger = validate_outputs(self.output, self.source, SKILL)
        self.assertEqual(metadata["incomplete_reason"], "worker_unavailable")
        self.assertEqual(findings, [])
        self.assertEqual(ledger, [])

    def test_empty_ledger_cannot_claim_complete(self):
        self.metadata("complete")
        with self.assertRaisesRegex(ReviewError, "空覆盖"):
            validate_outputs(self.output, self.source, SKILL)

    def test_complete_source_coverage_passes_original_ledger_validator(self):
        refs = {"surface": "example.py#entry", "boundary": "example.py#value",
                "subsystem": "example.py", "attack_class": "ATTACK-CLASSES.md#Access control"}
        unit = {
            "coverage_id": "::".join(quote(value, safe="-._~") for value in refs.values()),
            "canonical_refs": refs, "surface": "entry", "boundary": "value",
            "subsystem": "example", "attack_class": "Access control",
            "starting_paths": ["example.py"],
            "ordinary_attack_class_block": refs["attack_class"],
            "selected_companion_blocks": [], "excluded_blocks": [],
            "prior_status": "none", "attempts": [], "wave": 1,
            "status": "covered", "agent_id": "hunter",
            "reviewed_paths": ["example.py"], "result_fingerprints": [], "unresolved": [],
            "local_checks": [{"agent_id": "hunter", "reviewed_paths": ["example.py"],
                              "invariant": "No external input", "method": "source",
                              "result": "Only a constant declaration", "artifact": None}],
        }
        (self.output / "coverage-ledger.json").write_text(json.dumps([unit]))
        self.metadata("complete")
        metadata, findings, ledger = validate_outputs(self.output, self.source, SKILL)
        self.assertEqual(metadata["run_status"], "complete")
        self.assertEqual(len(ledger), 1)

    def test_missing_report_rejected(self):
        (self.output / "NEEDS-VALIDATION.md").unlink()
        with self.assertRaisesRegex(ReviewError, "产物缺失"):
            validate_outputs(self.output, self.source, SKILL)

    def test_confirmed_disallowed_without_execution(self):
        (self.output / "findings.json").write_text('[{"verdict":"confirmed"}]')
        with self.assertRaisesRegex(ReviewError, "不能产出 confirmed"):
            validate_outputs(self.output, self.source, SKILL)

    def test_original_schema_rejects_fabricated_record(self):
        (self.output / "findings.json").write_text('[{"verdict":"needs_validation","title":"demo"}]')
        with self.assertRaisesRegex(ReviewError, "原版六阶段校验失败"):
            validate_outputs(self.output, self.source, SKILL)
