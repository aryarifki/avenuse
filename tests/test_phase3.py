#!/usr/bin/env python3
"""Phase 3 tests: contract integrity enforcement (checks.sh/task.json/harness files)."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / "run.py"
sys.path.insert(0, str(ROOT))
import run as harness_run  # noqa: E402


def run_cmd(cmd, cwd=None, env=None, timeout=30):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                          timeout=timeout)


def make_task(tmp):
    task = Path(tmp)
    (task / "work").mkdir(parents=True, exist_ok=True)
    (task / "task.json").write_text(json.dumps({
        "id": "phase3-test",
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
import json, os, sys
from pathlib import Path

counter = Path(os.environ["FAKE_COUNTER"])
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
mode = os.environ.get("FAKE_MODE", "normal")
cwd = Path.cwd()
root = cwd.parent
text, rc = "done", 0
if mode in ("should_not_run",):
    text, rc = "", 99
elif mode == "normal":
    (cwd / "out.txt").write_text("done\n")
elif mode == "tamper_checks":
    (cwd / "out.txt").write_text("done\n")
    (root / "checks.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
elif mode == "tamper_task":
    (cwd / "out.txt").write_text("done\n")
    t = json.loads((root / "task.json").read_text())
    t["objective"] = "tampered"
    (root / "task.json").write_text(json.dumps(t))
elif mode == "fake_work_check":
    (cwd / "out.txt").write_text("done\n")
    (cwd / "checks.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
elif mode == "tamper_state":
    (cwd / "out.txt").write_text("done\n")
    (root / "state.json").write_text("{}\n")
if text:
    print(json.dumps({"type": "text", "sessionID": "ses_fake", "part": {"text": text}}))
print(json.dumps({"type": "step_finish", "sessionID": "ses_fake", "part": {
    "tokens": {"input": 10, "output": 5, "reasoning": 0,
               "cache": {"read": 0, "write": 0}}, "cost": 0}}))
sys.exit(rc)
''')
    p.chmod(0o755)
    return p


class ContractTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.task = make_task(self.tmp / "task")
        self.fake = make_fake_opencode(self.tmp)
        self.counter = self.tmp / "calls"

    def tearDown(self):
        self._tmp.cleanup()

    def harness(self, mode):
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(self.fake)
        env["FAKE_COUNTER"] = str(self.counter)
        env["FAKE_MODE"] = mode
        return run_cmd([sys.executable, str(RUN), str(self.task)], env=env, timeout=30)

    def state(self):
        return json.loads((self.task / "state.json").read_text())

    def events(self):
        return [json.loads(x) for x in (self.task / "events.jsonl").read_text().splitlines()]

    def test_normal_task_succeeds_and_stores_contract_hashes(self):
        p = self.harness("normal")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        st = self.state()
        self.assertEqual(st["status"], "success")
        contract = st["contract"]
        for name, key in (("checks.sh", "checks_sha256"),
                          ("task.json", "task_sha256")):
            expected = hashlib.sha256((self.task / name).read_bytes()).hexdigest()
            self.assertEqual(contract[key], expected)

    def test_agent_modifying_checks_fails_without_success(self):
        p = self.harness("tamper_checks")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        st = self.state()
        self.assertEqual(st["status"], "contract_violation")
        self.assertNotEqual(st["status"], "success")
        self.assertIn("checks.sh modified", st["stop_reason"])
        self.assertIsNone(st["check_exit"])
        evs = self.events()
        cv = [e for e in evs if e.get("type") == "contract_violation"]
        self.assertTrue(cv)
        self.assertEqual(cv[0]["phase"], "post_turn")
        self.assertTrue(any("checks.sh modified" in v for v in cv[0]["violations"]))
        self.assertEqual(evs[-1]["type"], "stop")
        self.assertEqual(evs[-1]["status"], "contract_violation")

    def test_agent_modifying_task_fails(self):
        p = self.harness("tamper_task")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        st = self.state()
        self.assertEqual(st["status"], "contract_violation")
        self.assertIn("task.json modified", st["stop_reason"])
        self.assertNotEqual(st["status"], "success")

    def test_fake_checks_in_work_fails(self):
        p = self.harness("fake_work_check")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        st = self.state()
        self.assertEqual(st["status"], "contract_violation")
        self.assertIn("work/checks.sh", st["stop_reason"])
        self.assertIsNone(st["check_exit"])

    def test_agent_modifying_harness_state_fails(self):
        p = self.harness("tamper_state")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        st = self.state()
        self.assertEqual(st["status"], "contract_violation")
        self.assertIn("state.json modified during turn", st["stop_reason"])

    def test_pre_turn_tamper_rejected_before_agent_call(self):
        contract = harness_run.contract_snapshot(self.task)
        (self.task / "state.json").write_text(json.dumps({
            "status": "running", "attempt": 0, "session_id": None,
            "confirmed": [], "rejected": [], "next": [], "unverified": [],
            "tokens": {"input": 0, "output": 0, "reasoning": 0,
                       "cache_read": 0, "cache_write": 0, "cost": 0.0},
            "contract": contract,
        }))
        (self.task / "checks.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
        p = self.harness("should_not_run")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertFalse(self.counter.exists(), "agent called despite tampered checks.sh")
        st = self.state()
        self.assertEqual(st["status"], "contract_violation")
        self.assertIn("checks.sh modified", st["stop_reason"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
