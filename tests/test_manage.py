#!/usr/bin/env python3
"""Tests for manage.py queue/CLI: list, status, run, reset."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANAGE = ROOT / "manage.py"
sys.path.insert(0, str(ROOT))


def run_cmd(cmd, env=None, timeout=30):
    return subprocess.run(cmd, env=env, capture_output=True, text=True,
                          timeout=timeout)


def make_task(tasks_dir, name):
    task = Path(tasks_dir) / name
    (task / "work").mkdir(parents=True, exist_ok=True)
    (task / "task.json").write_text(json.dumps({
        "id": f"id-{name}",
        "agent": "min",
        "objective": "Create out.txt containing done",
        "constraints": ["Only create or edit files inside work/"],
        "acceptance": ["checks.sh exits 0"],
        "budget": {"attempts": 4, "tokens": 40000, "stall": 2, "minutes": 1},
        "delivery": "out.txt",
    }))
    (task / "checks.sh").write_text(
        '#!/usr/bin/env bash\nset -u\n'
        'test -f out.txt && [ "$(tr -d \'[:space:]\' < out.txt)" = "done" ]\n'
    )
    return task


def make_fake_opencode(tmp):
    p = Path(tmp) / "fake-opencode"
    p.write_text(r'''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
cwd = Path.cwd()
counter = Path(os.environ["FAKE_COUNTER"])
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
(cwd / "out.txt").write_text("done\n")
time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
print(json.dumps({"type": "text", "sessionID": "ses_fake", "part": {"text": "done"}}))
print(json.dumps({"type": "step_finish", "sessionID": "ses_fake", "part": {
    "tokens": {"input": 10, "output": 5, "reasoning": 0,
               "cache": {"read": 0, "write": 0}}, "cost": 0}}))
sys.exit(0)
''')
    p.chmod(0o755)
    return p


class ManageTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.tasks = self.tmp / "tasks"
        self.tasks.mkdir()
        self.fake = make_fake_opencode(self.tmp)
        self.counter = self.tmp / "calls"

    def tearDown(self):
        self._tmp.cleanup()

    def manage(self, *args, env=None):
        return run_cmd([sys.executable, str(MANAGE), *args,
                        "--tasks-dir", str(self.tasks)], env=env)

    def test_list_and_status_aggregate_json(self):
        a = make_task(self.tasks, "alpha")
        b = make_task(self.tasks, "beta")
        (a / "state.json").write_text(json.dumps({
            "status": "success", "attempt": 1, "stop_reason": None,
            "tokens": {"input": 10, "output": 5, "reasoning": 0,
                       "cache_read": 0, "cache_write": 0, "cost": 0.25},
        }))
        (a / "events.jsonl").write_text("")
        p = self.manage("list", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = json.loads(p.stdout)
        names = [t["name"] for t in data["tasks"]]
        self.assertEqual(names, ["alpha", "beta"])
        self.assertEqual(data["aggregate"]["by_status"],
                         {"success": 1, "missing": 1})
        self.assertEqual(data["aggregate"]["tasks"], 2)

        p = self.manage("status", "alpha", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = json.loads(p.stdout)
        self.assertEqual([t["name"] for t in data["tasks"]], ["alpha"])
        self.assertEqual(data["aggregate"]["total_tokens"], 15)
        self.assertAlmostEqual(data["aggregate"]["cost"], 0.25)

        p = self.manage("status", "beta")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("AGGREGATE", p.stdout)
        self.assertIn("missing=1", p.stdout)

    def test_run_defaults_to_non_success_tasks_and_aggregates(self):
        a = make_task(self.tasks, "pending_a")
        b = make_task(self.tasks, "pending_b")
        c = make_task(self.tasks, "done_c")
        (c / "state.json").write_text(json.dumps({
            "status": "success", "attempt": 1, "stop_reason": None,
            "tokens": {"input": 1, "output": 1, "reasoning": 0,
                       "cache_read": 0, "cache_write": 0, "cost": 0.0},
        }))
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(self.fake)
        env["FAKE_COUNTER"] = str(self.counter)
        p = self.manage("run", "--json", env=env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = json.loads(p.stdout)
        self.assertEqual([r["name"] for r in data["results"]],
                         ["pending_a", "pending_b"])
        self.assertTrue(all(r["rc"] == 0 for r in data["results"]))
        self.assertEqual(data["aggregate"]["by_status"], {"success": 2})
        self.assertEqual(data["aggregate"]["run_failures"], 0)
        self.assertEqual((a / "work" / "out.txt").read_text(), "done\n")
        self.assertEqual((b / "work" / "out.txt").read_text(), "done\n")
        self.assertFalse((c / "work" / "out.txt").exists())
        self.assertEqual(self.counter.read_text(), "2")

    def test_run_parallel_runs_independent_tasks_concurrently(self):
        import time
        names = ["par_a", "par_b", "par_c"]
        for name in names:
            make_task(self.tasks, name)
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(self.fake)
        env["FAKE_COUNTER"] = str(self.counter)
        env["FAKE_SLEEP"] = "0.4"
        t0 = time.time()
        p = self.manage("run", "--parallel", "3", "--json", env=env)
        elapsed = time.time() - t0
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = json.loads(p.stdout)
        self.assertEqual([r["name"] for r in data["results"]], names)
        self.assertTrue(all(r["rc"] == 0 for r in data["results"]))
        self.assertEqual(data["aggregate"]["by_status"], {"success": 3})
        for name in names:
            self.assertEqual((self.tasks / name / "work" / "out.txt").read_text(),
                             "done\n")
        # 3 tasks x 0.4s sleep: sequential would be >= 1.2s; parallel must beat it.
        self.assertLess(elapsed, 1.0, f"parallel run took {elapsed:.2f}s")

    def test_reset_removes_state_logs_but_keeps_work(self):
        t = make_task(self.tasks, "gamma")
        (t / "work" / "deliverable.txt").write_text("keep-me")
        for name in ("state.json", "events.jsonl", "effects.json",
                     "effects.lock", "policy_violations.jsonl"):
            (t / name).write_text("{}")
        (t / "logs").mkdir()
        (t / "logs" / "turn-001.stdout.jsonl").write_text("x")
        (t / "effect_logs").mkdir()
        (t / "effect_logs" / "k.log").write_text("x")
        p = self.manage("reset", "gamma", "--logs", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["reset"][0]["name"], "gamma")
        for name in ("state.json", "events.jsonl", "effects.json",
                     "effects.lock", "policy_violations.jsonl"):
            self.assertFalse((t / name).exists(), name)
        self.assertFalse((t / "logs").exists())
        self.assertFalse((t / "effect_logs").exists())
        self.assertEqual((t / "work" / "deliverable.txt").read_text(), "keep-me")

    def test_reset_requires_target_and_all_resets_everything(self):
        make_task(self.tasks, "one")
        make_task(self.tasks, "two")
        p = self.manage("reset")
        self.assertNotEqual(p.returncode, 0)
        p = self.manage("reset", "--all", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = json.loads(p.stdout)
        self.assertEqual(sorted(x["name"] for x in data["reset"]), ["one", "two"])

    def test_unknown_task_fails(self):
        p = self.manage("status", "does-not-exist")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("unknown task", p.stderr + p.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
