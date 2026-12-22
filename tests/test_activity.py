import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend import activity, main
from ca_bridge.telemetry import SessionActivity
from test_audits import source_archive


SAMPLE = """D01 P01 23:59:57 general-purpose A01
D02 P01 23:59:58 Explore A02
D03 P01 23:59:59 Explore A02
D04 P01 00:00:00 Explore ?
Parse statistics : {'bad_time_or_json': 3}
A02 ? calls 2 events 8 start 00:00:01 end 00:00:08 span 6.7 s
A01 ? calls 1 events 7 start 23:59:59 end 00:00:04 span 5.2 s
Recent SubAgent Files 2 Storage 1.5 MiB"""


class Statistics(unittest.TestCase):
    def test_midnight_reused_agent_and_partial_mapping(self):
        result = activity.parse_summary(SAMPLE)
        self.assertEqual((result["delegations"], result["mapped"], result["distinct"]), (4, 3, 2))
        self.assertEqual(result["peak_agents"], ["A01", "A02"])
        self.assertEqual(result["roles"], {"general-purpose": 1, "Explore": 1})
        self.assertEqual(result["events"], 15)
        self.assertEqual(result["window_ms"], 11000)
        self.assertEqual(result["agents"][1]["span_ms"], 6700)
        self.assertEqual(result["agents"][1]["calls"], 2)
        self.assertEqual(result["bytes"], 1572864)
        self.assertEqual(result["skipped"], 3)
        self.assertIsNone(result["calls"][-1]["agent"])

    def test_adjacent_intervals_and_unlinked(self):
        result = activity.parse_summary(SAMPLE.replace("00:00:04 span 5.2", "00:00:01 span 2.1") +
                                        "\nA03 ? calls 1 events 100 start 00:00:00 end 00:00:20 span 20 s")
        self.assertEqual(result["peak"], 1)
        self.assertEqual(result["unlinked"], 1)
        self.assertEqual(result["events"], 15)
        self.assertIsNone(activity.parse_summary("D01 P01 10:01:01 Explore A01")["agents"][0]["span_ms"])

    def test_preserve_aliases_for_partial_extract(self):
        result = activity.parse_summary("D07 P03 09:00:00 Explore A09\nD08 P01 09:01:00 Plan A10")
        self.assertEqual(result["calls"][0]["id"], "D07")
        self.assertEqual(result["agents"][0]["parent"], "P03")
        self.assertEqual(result["agents"][0]["id"], "A09")
        self.assertEqual(result["parents"], 2)

    def test_reject_invalid_rows(self):
        for raw in ("", "password", SAMPLE + "\n" + SAMPLE, SAMPLE.replace("Explore", "private"),
                    SAMPLE.replace("span 5.2", "span 15"), SAMPLE.replace("D02 P01", "D02 P02"),
                    SAMPLE.replace("23:", "27:"), SAMPLE.replace("D02", "D01")):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                activity.parse_summary(raw)

    def test_tracker_isolates_sessions_and_validates_bridge(self):
        tracker = activity.Tracker()
        snapshot = {"calls": [{"agent": 1, "role": "Explore", "at": 100}],
                    "agents": [{"agent": 1, "events": 5, "first": 110, "last": 200}]}
        def request(method, url, timeout):
            self.assertEqual((method, url), ("GET", "/progress/attempt"))
            return {"activity": snapshot}

        tracker.begin("attempt", request)
        self.assertEqual(tracker.summary(live=True)["distinct"], 1)
        tracker.finish(snapshot)
        tracker.begin("next", request)
        tracker.finish(snapshot)
        tracker.begin("malformed", request)
        tracker.finish({**snapshot, "unexpected": "private"})
        result = tracker.summary()
        self.assertEqual((result["parents"], result["distinct"], result["missing"]), (2, 2, 1))
        self.assertNotIn("private", json.dumps(result))
        self.assertIsNone(activity.Tracker().summary())


class Collector(unittest.TestCase):
    def test_repeated_polls_skip_complete_files_but_finish_partial_lines(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        sid = str(uuid4())
        folder = home / ".cac/projects/test" / sid / "subagents"
        folder.mkdir(parents=True)
        child = folder / "agent-1.jsonl"
        event = b'{"type":"assistant","timestamp":101}\n'
        child.write_bytes(event)
        collector = SessionActivity(home)
        collector.bind(sid)
        first = collector.snapshot()
        with patch.object(Path, "open", side_effect=AssertionError("unchanged transcript reopened")):
            self.assertEqual(collector.snapshot(), first)
        with child.open("ab") as stream:
            stream.write(event.rstrip())
        collector.snapshot()
        self.assertEqual(collector.events["1"]["events"], 1)
        final = collector.snapshot(final=True)
        self.assertEqual(collector.events["1"]["events"], 2)
        self.assertEqual(final["bytes"], child.stat().st_size)
        self.assertEqual(collector.snapshot(final=True), final)

    def test_scoped_incremental_and_redacted(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        sid = str(uuid4())
        folder = home / ".cac/projects/project"
        children = folder / sid / "subagents"
        children.mkdir(parents=True)
        parent = folder / (sid + ".jsonl")
        child = children / "agent-child-private.jsonl"
        collector = SessionActivity(home)
        collector.bind(sid)
        self.assertIsNone(collector.snapshot(final=True))
        other = folder / (str(uuid4()) + ".jsonl")
        other.write_text("broken unrelated transcript\n")
        (children / "agent-link.jsonl").symlink_to(other)
        call = dict(type="tool_use", name="Task", id="private-id",
                    input=dict(subagent_type="Explore", prompt="private-prompt"))
        line = json.dumps(dict(type="assistant", message=dict(content=[call]), timestamp=100)) + "\n"
        parent.write_text(line + line + json.dumps(dict(type="user", toolUseResult={"agentId": "child-private"},
                          message=dict(content=[dict(type="tool_result", tool_use_id="private-id")]))) + "\n")
        event = dict(type="assistant", agentId="child-private", timestamp=101,
                     message=dict(role="assistant", content="private content"))
        child.write_text(json.dumps({**event, "padding": "x" * 1048577}) + "\n")
        with parent.open("a") as stream:
            print(json.dumps({**event, "isSidechain": True}), file=stream)
        snapshot = collector.snapshot(final=True)
        self.assertEqual(snapshot["files"], 1)
        self.assertEqual(snapshot["agents"][0]["events"], 1)
        self.assertEqual(snapshot["skipped"], 0)
        with child.open("a") as stream:
            print(json.dumps({**event, "timestamp": 106}), file=stream)
            print("bad event", file=stream)
        result = collector.snapshot(final=True)
        self.assertEqual(result["calls"], [{"agent": 1, "role": "Explore", "at": 100000}])
        self.assertEqual(result["agents"], [{"agent": 1, "first": 101000, "last": 106000, "events": 2}])
        self.assertEqual(result["skipped"], 1)
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn(sid, json.dumps(result))
        self.assertEqual(collector.snapshot(final=True), result)


class ImportActivity(unittest.TestCase):
    def test_scoped_persistence_validation_and_clear(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(main, "DATA", root))
        def create(client, mode):
            job = client.post("/api/audits?filename=test.zip&mode=" + mode, content=source_archive(),
                              headers={"Content-Type": "application/octet-stream"}).json()
            return "/api/audits/" + job["id"]

        headers = {"Content-Type": "text/plain"}
        with TestClient(main.app) as client:
            job = create(client, "audit")
            other = create(client, "audit")
            threat = create(client, "threat")
            url = job + "/activity"
            self.assertEqual(client.put(threat + "/activity", headers=headers, content=SAMPLE).status_code, 409)
            self.assertEqual(client.put(url, content=SAMPLE).status_code, 415)
            large = "\n".join(f"D{i} P10001 09:00:00 Explore A10002" for i in range(1, 10002))
            self.assertGreater(len(large), 256 * 1024)
            result = client.put(url, headers=headers, content=large).json()["agent_activity"]
            self.assertEqual((result["distinct"], result["delegations"]), (1, 10001))
            self.assertEqual(result["agents"][0]["id"], "A10002")
            data = client.put(url, headers=headers, content=SAMPLE).json()
            self.assertEqual(data["agent_activity"]["source"], "manual")
            self.assertEqual(data["status"], "waiting")
            self.assertIsNone(data["report"])
            self.assertIsNone(client.get(other).json()["agent_activity"])
            self.assertEqual(client.put(url, headers=headers, content="private").status_code, 422)
        with TestClient(main.app) as client:
            self.assertEqual(client.get(job).json()["agent_activity"]["peak"], 2)
            self.assertIsNone(client.delete(url).json()["agent_activity"])
            self.assertEqual(client.get(job).status_code, 200)
