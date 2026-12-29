#!/usr/bin/env python3
"""Phase 6 tests: learning loop from failed runs (learn.py)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEARN = ROOT / "learn.py"


def write_task(tasks_dir, name, budget=None, objective="Create out.txt containing done"):
    task = Path(tasks_dir) / name
    (task / "work").mkdir(parents=True, exist_ok=True)
    task_doc = {
        "id": name,
        "agent": "min",
        "objective": objective,
        "constraints": ["Only create or edit files inside work/"],
        "acceptance": ["checks.sh exits 0"],
        "budget": budget or {"attempts": 4, "tokens": 40000,
                             "stall": 2, "minutes": 1},
        "delivery": "out.txt",
    }
    (task / "task.json").write_text(json.dumps(task_doc))
    (task / "checks.sh").write_text(
        '#!/usr/bin/env bash\nset -u\n'
        'test -f out.txt && [ "$(tr -d \'[:space:]\' < out.txt)" = "done" ]\n'
    )
    return task


def write_state(task, status, stop_reason=None, attempt=0, tokens=None,
                check_tail=""):
    (task / "state.json").write_text(json.dumps({
        "status": status, "stop_reason": stop_reason, "attempt": attempt,
        "tokens": tokens or {"input": 100, "output": 10, "reasoning": 0,
                             "cache_read": 0, "cache_write": 0, "cost": 0.0},
        "check_tail": check_tail,
    }))


def write_events(task, events):
    (task / "events.jsonl").write_text(
        "\n".join(json.dumps(e) for e in events) + "\n")


def make_fake_opencode(tmp, succeed=True):
    p = Path(tmp) / "fake-opencode"
    p.write_text(r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
if os.environ.get("FAKE_SUCCEED") == "1":
    (Path.cwd() / "out.txt").write_text("done\n")
print(json.dumps({"type": "text", "sessionID": "ses_fake",
                  "part": {"text": "done"}}))
print(json.dumps({"type": "step_finish", "sessionID": "ses_fake", "part": {
    "tokens": {"input": 10, "output": 5, "reasoning": 0,
               "cache": {"read": 0, "write": 0}}, "cost": 0}}))
sys.exit(0)
''')
    p.chmod(0o755)
    return p


class LearnTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.tasks = self.tmp / "tasks"
        self.tasks.mkdir()
        self.ledger = self.tmp / "lessons.jsonl"
        self.trials = self.tmp / "trials"

    def tearDown(self):
        self._tmp.cleanup()

    def learn(self, *args, env=None):
        return subprocess.run(
            [sys.executable, str(LEARN), *args,
             "--tasks-dir", str(self.tasks), "--ledger", str(self.ledger)],
            env=env, capture_output=True, text=True, timeout=60)

    def test_report_classifies_failures_and_proposes_one_change(self):
        ok = write_task(self.tasks, "ok")
        write_state(ok, "success", None, 1)
        write_task(self.tasks, "never_run")

        a = write_task(self.tasks, "attempts",
                       {"attempts": 4, "tokens": 40000, "stall": 2, "minutes": 1})
        write_state(a, "budget", "attempts_exhausted", 4)
        t = write_task(self.tasks, "tokens",
                       {"attempts": 4, "tokens": 1000, "stall": 2, "minutes": 1})
        write_state(t, "budget", "token_budget_exceeded", 2)
        tt = write_task(self.tasks, "turn",
                        {"attempts": 4, "tokens": 40000, "turn_tokens": 1000,
                         "stall": 2, "minutes": 1})
        write_state(tt, "budget", "turn_token_budget_exceeded", 1)
        write_events(tt, [{"type": "turn", "attempt": 1,
                           "outcome": "turn_token_budget_exceeded",
                           "turn_tokens_used": 1500}])
        tm = write_task(self.tasks, "time",
                        {"attempts": 4, "tokens": 40000, "stall": 2,
                         "minutes": 1, "total_minutes": 10})
        write_state(tm, "budget", "time_budget_exceeded", 2)
        write_events(tm, [{"type": "turn", "attempt": 1, "timed_out": False},
                          {"type": "turn", "attempt": 2, "timed_out": False}])
        to = write_task(self.tasks, "timeout",
                        {"attempts": 4, "tokens": 40000, "stall": 2,
                         "minutes": 10, "total_minutes": 30})
        write_state(to, "budget", "time_budget_exceeded", 3)
        write_events(to, [{"type": "turn", "attempt": 1, "timed_out": True}])
        st = write_task(self.tasks, "stall")
        write_state(st, "stall", "stall_limit_reached", 2)
        cv = write_task(self.tasks, "contract")
        write_state(cv, "contract_violation", "checks.sh modified", 1)
        pv = write_task(self.tasks, "policy")
        write_state(pv, "policy_violation", "direct effect policy violation: curl", 1)

        self.ledger.write_text(json.dumps({
            "type": "lesson", "task": "old", "signature": "attempts_exhausted",
            "proposal": {"path": "budget.attempts", "old": 1, "new": 2},
            "outcome": "adopted"}) + "\n")

        p = self.learn("report", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = json.loads(p.stdout)
        self.assertEqual(data["tasks_scanned"], 10)
        self.assertEqual(data["failures"], 8)
        self.assertEqual(data["lessons_total"], 1)
        by = data["by_signature"]
        self.assertNotIn("success", by)
        self.assertEqual(by["attempts_exhausted"]["proposal"]["new"], 5)
        self.assertEqual(by["token_budget_exceeded"]["proposal"],
                         {"path": "budget.tokens", "old": 1000, "new": 2000,
                          "reason": "total token budget exhausted"})
        self.assertEqual(by["turn_token_budget_exceeded"]["proposal"]["new"], 3000)
        self.assertEqual(by["time_budget_exceeded"]["tasks"], ["time", "timeout"])
        self.assertEqual(by["time_budget_exceeded"]["adopted"], 0)
        self.assertEqual(by["attempts_exhausted"]["adopted"], 1)
        # timeout task proposes minutes; no-timeout time task proposes total_minutes
        self.assertEqual(by["time_budget_exceeded"]["proposal"]["path"],
                         "budget.total_minutes")
        runs = {r["task"]: r for r in data["runs"]}
        self.assertEqual(runs["timeout"]["proposal"]["path"], "budget.minutes")
        self.assertEqual(runs["timeout"]["proposal"]["new"], 20)
        self.assertIsNone(runs["stall"]["proposal"])
        self.assertIn("contract violation", runs["contract"]["manual_reason"])
        self.assertIsNone(runs["policy"]["proposal"])

    def test_experiment_adopts_change_and_mirrors_successful_run(self):
        fake = make_fake_opencode(self.tmp, True)
        t = write_task(self.tasks, "low_attempts",
                       {"attempts": 1, "tokens": 40000, "stall": 2, "minutes": 1})
        write_state(t, "budget", "attempts_exhausted", 4)
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(fake)
        env["FAKE_SUCCEED"] = "1"
        p = self.learn("experiment", "low_attempts",
                       "--trials-dir", str(self.trials), "--json", env=env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["outcome"], "adopted")
        self.assertEqual(out["proposal"]["old"], 1)
        self.assertEqual(out["proposal"]["new"], 2)
        task = json.loads((t / "task.json").read_text())
        self.assertEqual(task["budget"]["attempts"], 2)
        state = json.loads((t / "state.json").read_text())
        self.assertEqual(state["status"], "success")
        self.assertEqual(state["attempt"], 1)  # fresh trial, not continued attempt 5
        self.assertEqual((t / "work" / "out.txt").read_text(), "done\n")
        trial = Path(out["trial"]["dir"])
        self.assertTrue((trial / "original_failed" / "state.json").exists())
        lessons = [json.loads(l) for l in self.ledger.read_text().splitlines()]
        self.assertEqual(len(lessons), 1)
        self.assertEqual(lessons[0]["outcome"], "adopted")
        self.assertEqual(lessons[0]["proposal"]["path"], "budget.attempts")

    def test_experiment_rejects_and_leaves_original_untouched(self):
        fake = make_fake_opencode(self.tmp, False)
        t = write_task(self.tasks, "still_broken",
                       {"attempts": 1, "tokens": 40000, "stall": 2, "minutes": 1})
        write_state(t, "budget", "attempts_exhausted", 4)
        before_task = (t / "task.json").read_text()
        before_state = (t / "state.json").read_text()
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(fake)
        env["FAKE_SUCCEED"] = "0"
        p = self.learn("experiment", "still_broken",
                       "--trials-dir", str(self.trials), "--json", env=env)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["outcome"], "rejected")
        self.assertNotEqual(out["trial"]["status"], "success")
        self.assertEqual((t / "task.json").read_text(), before_task)
        self.assertEqual((t / "state.json").read_text(), before_state)
        lessons = [json.loads(l) for l in self.ledger.read_text().splitlines()]
        self.assertEqual(lessons[0]["outcome"], "rejected")

    def test_experiment_skips_manual_and_success_tasks(self):
        fake = make_fake_opencode(self.tmp, True)
        cv = write_task(self.tasks, "contract")
        write_state(cv, "contract_violation", "checks.sh modified", 1)
        p = self.learn("experiment", "contract",
                       "--trials-dir", str(self.trials), "--json")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["outcome"], "manual")
        self.assertEqual(out["signature"], "contract_violation")
        self.assertFalse(self.trials.exists())

        ok = write_task(self.tasks, "done")
        write_state(ok, "success", None, 2)
        p = self.learn("experiment", "done",
                       "--trials-dir", str(self.trials), "--json")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["outcome"], "skipped")


if __name__ == "__main__":
    unittest.main(verbosity=2)
