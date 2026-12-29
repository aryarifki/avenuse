#!/usr/bin/env python3
"""Tests for report.py task summary."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "report.py"
sys.path.insert(0, str(ROOT))
import report  # noqa: E402


class ReportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.task = Path(self._tmp.name)
        (self.task / "task.json").write_text(json.dumps({"id": "demo"}))
        (self.task / "state.json").write_text(json.dumps({
            "status": "success", "stop_reason": None, "attempt": 2,
            "started_at": 1000, "deadline_at": 1300,
            "tokens": {"input": 100, "output": 20, "reasoning": 5,
                       "cache_read": 30, "cache_write": 4, "cost": 0.0123456},
        }))
        events = [
            {"ts": 1060, "type": "turn", "attempt": 1, "rc": 124,
             "outcome": "outcome_unknown", "exit": 1, "secs": 120.0,
             "timed_out": True, "session": "ses_1", "unknown_reason": "turn timeout",
             "tokens": {"input": 60, "output": 10, "reasoning": 2,
                        "cache_read": 0, "cache_write": 0, "cost": 0.0}},
            {"ts": 1061, "type": "recovery", "attempt": 1, "outcome": "still_failing",
             "exit": 1, "effects": [], "pending_effects": ["pending:op"]},
            {"ts": 1120, "type": "turn", "attempt": 2, "rc": 0,
             "outcome": "confirmed", "exit": 0, "secs": 8.1,
             "timed_out": False, "session": "ses_1",
             "tokens": {"input": 40, "output": 10, "reasoning": 3,
                        "cache_read": 30, "cache_write": 4, "cost": 0.0123456}},
        ]
        (self.task / "events.jsonl").write_text(
            "\n".join(json.dumps(e) for e in events) + "\nnot-json\n")
        (self.task / "effects.json").write_text(json.dumps({
            "version": 1,
            "operations": {
                "pending:op": {"status": "outcome_unknown", "attempts": 1, "exit": 7},
                "done:op": {"status": "confirmed", "attempts": 1, "exit": 0,
                            "confirmed_by": "command_exit_0"},
            },
        }))

    def tearDown(self):
        self._tmp.cleanup()

    def test_summarize_tokens_timeouts_and_pending_effects(self):
        s = report.summarize(self.task)
        self.assertEqual(s["id"], "demo")
        self.assertEqual(s["status"], "success")
        self.assertEqual(s["total_tokens"], 159)
        self.assertEqual(s["tokens"]["cache_read"], 30)
        self.assertEqual(s["timeouts"], 1)
        self.assertEqual(s["elapsed_secs"], 120.0)
        self.assertEqual(len(s["turns"]), 2)
        self.assertEqual(s["turns"][0]["tokens_total"], 72)
        self.assertEqual(s["pending_effects"], ["pending:op"])
        self.assertEqual(len(s["recoveries"]), 1)
        self.assertEqual(s["recoveries"][0]["outcome"], "still_failing")

    def test_cli_json_and_text(self):
        p = subprocess.run([sys.executable, str(REPORT), "--json", str(self.task)],
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["pending_effects"], ["pending:op"])

        p = subprocess.run([sys.executable, str(REPORT), str(self.task)],
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("status: success", p.stdout)
        self.assertIn("timeouts: 1", p.stdout)
        self.assertIn("pending effects: pending:op", p.stdout)
        self.assertIn("done:op status=confirmed", p.stdout)

    def test_missing_state_is_graceful(self):
        empty = self.task / "empty"
        empty.mkdir()
        s = report.summarize(empty)
        self.assertEqual(s["status"], "missing")
        self.assertEqual(s["total_tokens"], 0)
        self.assertEqual(s["pending_effects"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
