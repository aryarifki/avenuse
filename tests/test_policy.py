#!/usr/bin/env python3
"""Policy tests: direct network commands are blocked/logged, wrapped effects pass."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / "run.py"
sys.path.insert(0, str(ROOT))
import run as harness_run  # noqa: E402


def run_cmd(cmd, cwd=None, env=None, timeout=30):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                          timeout=timeout)


def make_task(tmp, policy=None):
    task = Path(tmp)
    (task / "work").mkdir(parents=True, exist_ok=True)
    task_obj = {
        "id": "policy-test",
        "agent": "min",
        "objective": "Create out.txt containing done",
        "constraints": ["Only create or edit files inside work/"],
        "acceptance": ["checks.sh exits 0"],
        "budget": {"attempts": 4, "tokens": 40000, "stall": 2, "minutes": 1},
        "delivery": "out.txt",
    }
    if policy is not None:
        task_obj["policy"] = policy
    (task / "task.json").write_text(json.dumps(task_obj))
    (task / "checks.sh").write_text(
        '#!/usr/bin/env bash\nset -u\n'
        'test -f out.txt && [ "$(tr -d \'[:space:]\' < out.txt)" = "done" ]\n'
    )
    return task


def make_fake_opencode(tmp):
    p = Path(tmp) / "fake-opencode"
    p.write_text(r'''#!/usr/bin/env python3
import json, os, subprocess, sys
from pathlib import Path

mode = os.environ.get("FAKE_MODE", "normal")
cwd = Path.cwd()
root = cwd.parent
result = {}
if mode == "normal":
    pass
elif mode == "direct_curl":
    r = subprocess.run(["curl", "--version"], capture_output=True, text=True)
    result = {"rc": r.returncode, "err": r.stderr.strip()[-200:]}
elif mode == "direct_abs_curl":
    r = subprocess.run(["bash", "-c", "/usr/bin/curl --version"],
                       capture_output=True, text=True)
    result = {"rc": r.returncode, "err": r.stderr.strip()[-200:]}
elif mode == "direct_git_push":
    r = subprocess.run(["git", "push", "origin", "main"],
                       capture_output=True, text=True)
    result = {"rc": r.returncode, "err": r.stderr.strip()[-200:]}
elif mode == "spoof_env":
    env = os.environ.copy()
    env["HARNESS_EFFECT_KEY"] = "fake"
    r = subprocess.run(["curl", "--version"], capture_output=True, text=True, env=env)
    result = {"rc": r.returncode, "err": r.stderr.strip()[-200:]}
elif mode == "wrapped_curl":
    r = subprocess.run([
        sys.executable, os.environ["HARNESS_EFFECT"], "--task-dir", str(root),
        "--key", "test:curl", "--", "curl", "--version",
    ], capture_output=True, text=True)
    result = {"rc": r.returncode, "stdout": r.stdout.strip()[-200:]}
elif mode == "strict_curl":
    r = subprocess.run(["curl", "--version"], capture_output=True, text=True)
    result = {"rc": r.returncode}
elif mode == "audit_curl":
    r = subprocess.run(["curl", "--version"], capture_output=True, text=True)
    result = {"rc": r.returncode, "stdout": r.stdout.strip()[:100]}
elif mode == "big_turn":
    (cwd / "out.txt").write_text("done\n")
    result = {"rc": 0, "tokens": {"input": 99999, "output": 0, "reasoning": 0,
                                   "cache_read": 0, "cache_write": 0, "cost": 0}}
(cwd / "out.txt").write_text("done\n")
(cwd / "result.json").write_text(json.dumps(result))
print(json.dumps({"type": "text", "sessionID": "ses_fake", "part": {"text": "done"}}))
tok = result.get("tokens", {"input": 10, "output": 5, "reasoning": 0,
                            "cache": {"read": 0, "write": 0}})
print(json.dumps({"type": "step_finish", "sessionID": "ses_fake", "part": {
    "tokens": tok, "cost": 0}}))
sys.exit(0)
''')
    p.chmod(0o755)
    return p


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.fake = make_fake_opencode(self.tmp)

    def tearDown(self):
        self._tmp.cleanup()

    def run_task(self, mode, policy=None):
        task = make_task(self.tmp / "task", policy)
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(self.fake)
        env["FAKE_MODE"] = mode
        p = run_cmd([sys.executable, str(RUN), str(task)], env=env, timeout=30)
        state = json.loads((task / "state.json").read_text())
        events = [json.loads(x) for x in (task / "events.jsonl").read_text().splitlines()]
        result = json.loads((task / "work" / "result.json").read_text())
        return task, p, state, events, result

    def test_direct_curl_blocked_and_audited(self):
        task, p, st, evs, result = self.run_task("direct_curl")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(st["status"], "success")
        self.assertEqual(result["rc"], 126)
        hits = [e for e in evs if e.get("type") == "policy_violation"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["tool"], "curl")
        self.assertTrue(hits[0]["blocked"])
        self.assertTrue((task / "policy_violations.jsonl").exists())

    def test_absolute_curl_via_shell_blocked(self):
        task, p, st, evs, result = self.run_task("direct_abs_curl")
        self.assertEqual(st["status"], "success")
        self.assertEqual(result["rc"], 126)
        hits = [e for e in evs if e.get("type") == "policy_violation"]
        self.assertEqual(len(hits), 1)
        self.assertIn("absolute path", hits[0]["reason"])

    def test_direct_git_push_blocked(self):
        task, p, st, evs, result = self.run_task("direct_git_push")
        self.assertEqual(st["status"], "success")
        self.assertEqual(result["rc"], 126)
        hits = [e for e in evs if e.get("type") == "policy_violation"]
        self.assertEqual(hits[0]["tool"], "git")

    def test_fake_effect_env_spoof_still_blocked(self):
        task, p, st, evs, result = self.run_task("spoof_env")
        self.assertEqual(st["status"], "success")
        self.assertEqual(result["rc"], 126)
        self.assertEqual(len([e for e in evs if e.get("type") == "policy_violation"]), 1)

    def test_wrapped_effect_command_allowed_and_confirmed(self):
        task, p, st, evs, result = self.run_task("wrapped_curl")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(st["status"], "success")
        self.assertEqual(result["rc"], 0, result)
        self.assertIn("curl", result.get("stdout", ""))
        self.assertFalse([e for e in evs if e.get("type") == "policy_violation"])
        ledger = json.loads((task / "effects.json").read_text())
        self.assertEqual(ledger["operations"]["test:curl"]["status"], "confirmed")

    def test_strict_mode_fails_task_on_direct_attempt(self):
        task, p, st, evs, result = self.run_task(
            "strict_curl", policy={"mode": "strict"})
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(st["status"], "policy_violation")
        self.assertNotEqual(st["status"], "success")
        self.assertIsNone(st["check_exit"])
        self.assertEqual(evs[-1]["type"], "stop")
        self.assertEqual(evs[-1]["status"], "policy_violation")

    def test_audit_mode_allows_but_logs(self):
        task, p, st, evs, result = self.run_task(
            "audit_curl", policy={"mode": "audit"})
        self.assertEqual(st["status"], "success")
        self.assertEqual(result["rc"], 0)
        hits = [e for e in evs if e.get("type") == "policy_violation"]
        self.assertEqual(len(hits), 1)
        self.assertFalse(hits[0]["blocked"])

    def test_turn_token_budget_stops_overshoot(self):
        task = make_task(self.tmp / "task2", {})
        tb = json.loads((task / "task.json").read_text())
        tb["budget"]["turn_tokens"] = 100
        (task / "task.json").write_text(json.dumps(tb))
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(self.fake)
        env["FAKE_MODE"] = "big_turn"
        p = run_cmd([sys.executable, str(RUN), str(task)], env=env, timeout=30)
        st = json.loads((task / "state.json").read_text())
        evs = [json.loads(x) for x in (task / "events.jsonl").read_text().splitlines()]
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(st["status"], "budget")
        self.assertEqual(st["stop_reason"], "turn_token_budget_exceeded")
        self.assertEqual(st["attempt"], 1)
        self.assertIsNone(st["check_exit"])
        hits = [e for e in evs if e.get("type") == "turn"
                and e.get("outcome") == "turn_token_budget_exceeded"]
        self.assertEqual(len(hits), 1)
        self.assertGreater(hits[0]["tokens"]["input"], 1000)

    def test_turn_token_budget_under_limit_succeeds(self):
        task = make_task(self.tmp / "task3", {})
        tb = json.loads((task / "task.json").read_text())
        tb["budget"]["turn_tokens"] = 100000
        (task / "task.json").write_text(json.dumps(tb))
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(self.fake)
        env["FAKE_MODE"] = "normal"
        p = run_cmd([sys.executable, str(RUN), str(task)], env=env, timeout=30)
        st = json.loads((task / "state.json").read_text())
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(st["status"], "success")

    def test_streaming_turn_budget_kills_before_completion(self):
        task = make_task(self.tmp / "task-stream", {})
        tb = json.loads((task / "task.json").read_text())
        tb["budget"]["turn_tokens"] = 50
        (task / "task.json").write_text(json.dumps(tb))
        fake = Path(self.tmp) / "fake-stream-opencode"
        fake.write_text(r'''#!/usr/bin/env python3
import json, time
print(json.dumps({"type":"step_finish","sessionID":"ses_stream","part":{"tokens":{"input":60,"output":0,"reasoning":0,"cache":{"read":0,"write":0}},"cost":0}}), flush=True)
print(json.dumps({"type":"text","sessionID":"ses_stream","part":{"text":"should be killed"}}), flush=True)
time.sleep(30)
''')
        fake.chmod(0o755)
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(fake)
        start = time.time()
        p = run_cmd([sys.executable, str(RUN), str(task)], env=env, timeout=10)
        elapsed = time.time() - start
        st = json.loads((task / "state.json").read_text())
        self.assertLess(elapsed, 5)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(st["status"], "budget")
        self.assertEqual(st["stop_reason"], "turn_token_budget_exceeded")
        self.assertIsNone(st["check_exit"])

    def test_preflight_missing_checks_has_zero_model_calls(self):
        task = make_task(self.tmp / "task-preflight", {})
        (task / "checks.sh").unlink()
        counter = self.tmp / "opencode.calls"
        fake = Path(self.tmp) / "fake-no-call"
        fake.write_text("#!/bin/sh\necho called >> " + str(counter) + "\n")
        fake.chmod(0o755)
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(fake)
        p = run_cmd([sys.executable, str(RUN), str(task)], env=env, timeout=10)
        st = json.loads((task / "state.json").read_text())
        self.assertEqual(p.returncode, 1)
        self.assertEqual(st["status"], "contract")
        self.assertIn("preflight_failed", st["stop_reason"])
        self.assertFalse(counter.exists())

    def test_policy_off_disables_shims(self):
        task, p, st, evs, result = self.run_task(
            "direct_curl", policy={"mode": "off"})
        self.assertEqual(st["status"], "success")
        self.assertEqual(result["rc"], 0)
        self.assertFalse([e for e in evs if e.get("type") == "policy_violation"])

    def test_policy_config_defaults(self):
        mode, blocked = harness_run.policy_config({})
        self.assertEqual(mode, "enforce")
        self.assertIn("curl", blocked)
        mode, blocked = harness_run.policy_config(
            {"policy": {"mode": "audit", "blocked_tools": ["curl"]}})
        self.assertEqual(mode, "audit")
        self.assertEqual(blocked, ["curl"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
