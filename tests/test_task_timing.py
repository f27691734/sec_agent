import io
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from scripts import task_timing as timing


class TimingTests(unittest.TestCase):
    def test_overlap_excluded_from_dispatch_to_first_reply(self):
        # Child spans [10, 20], [40, 45], [42, 50], [80, 95]. The first
        # gap is covered by two overlapping starts, the second only in part.
        rows = [(7, 10, 20), (15, 40, 45), (25, 42, 50), (71, 80, 95)]
        agents = [dict(at=1000+a, first=1000+b, last=1000+c, calls=1) for a, b, c in rows]
        result = timing.intervals(dict(source="bridge", agents=agents), 1000, 100)
        dispatch = result["dispatch"]
        self.assertEqual(dispatch["before_first_pending_ms"], 3)
        self.assertEqual(dispatch["first_reply_ms"]["total"], 54)
        self.assertEqual(dispatch["between_pending_ms"], 29)
        self.assertEqual(dispatch["between_unattributed_ms"], 21)
        self.assertEqual(dispatch["longest_between_pending_ms"], 9)
        self.assertEqual(dispatch["pending_outside_spans_ms"], 32)
        self.assertEqual(dispatch["unattributed_ms"], 33)
        self.assertEqual(dispatch["longest_unattributed"][0],
                         dict(start_offset_ms=50, end_offset_ms=71, duration_ms=21))
        self.assertEqual(result["union_ms"] + dispatch["pending_outside_spans_ms"] +
                         dispatch["unattributed_ms"], 100)
        self.assertEqual(result["after_last_ms"], 5)

    def test_unknown_start_is_not_a_zero_delay(self):
        agents = [dict(at=10, first=1, last=10), dict(at=1, first=3, last=8, calls=2),
                  dict(first=2, last=6), dict(at=5, first=5, last=5)]
        result = timing.intervals(dict(source="bridge", agents=agents), 0, 12)
        self.assertEqual(result["dispatch"]["excluded"], 3)
        self.assertEqual(result["dispatch"]["first_reply_ms"]["samples"], 1)
        self.assertEqual(result["dispatch"]["first_reply_ms"]["median"], 0)
        self.assertIsNone(result["dispatch"]["longest_between_pending_ms"])

    def test_merge_intervals_not_sum_and_ignore_incomplete_data(self):
        spans = [(2, 12), (6, 8), (12, 15), (13, 17), (22, 25), (25, 25)]
        agents = [dict(first=1000+a, last=1000+b) for a, b in spans]
        agents.extend([dict(first=None, last=None), dict(first=900, last=905)])
        data = dict(source="bridge", agents=agents)
        result = timing.intervals(data, 1000, 30)
        self.assertEqual(result, dict(usable=6, excluded=2, before_first_ms=2, after_last_ms=5,
                                      union_ms=18, between_ms=5, longest_between_ms=5,
                                      longest_between_offset_ms=17))
        self.assertIsNone(timing.intervals({**data, "source": "manual"}, 1000, 30))
        self.assertIsNone(timing.intervals(data, None, 30))

    def test_missing_times_not_reported_as_zero_or_idle(self):
        result = timing.analyze({"status": "running", "report": None, "agent_activity": None})
        self.assertIsNone(result["run_elapsed_ms"])
        self.assertIsNone(result["child_spans"])
        self.assertIsNone(result["created_to_start_ms"])
        self.assertIsNone(result["call_times"]["first_text_ms"])

    def test_pre_start_and_call_statistics_redacted(self):
        job = dict(name="private", created_at="1970-01-01T00:00:15.010Z", run_started_ms=20000,
                   run_elapsed_ms=5000, stage="private",
                   report={"timings_ms": {"setup": 900, "private": 5},
                           "units": [{"paths": ["private"], "calls": [
                               {"duration_ms": 2500, "model": "private", "first_text_ms": 0},
                               {"duration_ms": 1000, "first_text_ms": None}]}]})
        result = timing.analyze(job)
        self.assertEqual(result["created_to_start_ms"], 4990)
        self.assertEqual(result["reported_ms"], {"setup": 900})
        self.assertEqual(result["call_times"]["duration_ms"]["median"], 1750)
        self.assertEqual(result["call_times"]["first_text_ms"]["samples"], 1)
        self.assertNotIn("private", json.dumps(result))

    def test_only_read_one_detail_without_forwarding_query_or_credentials(self):
        key = str(uuid4())
        with patch("http.client.HTTPConnection") as factory:
            client = factory.return_value
            response = io.BytesIO(b'{"status":"completed"}')
            response.status = 200
            client.getresponse.return_value = response
            data = timing.fetch("http://example.invalid:8089/#/audits/" + key + "/coverage?q=private")
            client.request.assert_called_once_with("GET", "/api/audits/" + key)
            self.assertEqual(data["status"], "completed")
            client.close.assert_called_once()
            for link in ("http://example.invalid/#/audits", "http://user:pass@example.invalid/#/audits/" + key):
                with self.assertRaises(ValueError):
                    timing.fetch(link)
            self.assertEqual(factory.call_count, 1)
