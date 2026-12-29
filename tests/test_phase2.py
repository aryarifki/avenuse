#!/usr/bin/env python3
"""Phase 2 tests: idempotent effects + outcome_unknown recovery."""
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
EFFECT = ROOT / "effect.py"
sys.path.insert(0, str(ROOT))
import run as harness_run  # noqa: E402


def run_cmd(cmd, cwd=None, env=None, timeout=30):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)


def make_task(tmp):
    task = Path(tmp)
    (task / "work").mkdir(parents=True, exist_ok=True)
    (task / "task.json").write_text(json.dumps({
        "id": "phase2-test",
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
mode = os.environ.get("FAKE_MODE", "two_turn")
cwd = Path.cwd()
text, rc = "done", 0
if mode == "timeout_partial":
    print(json.dumps({"type": "text", "sessionID": "ses_partial", "part": {"text": "working"}}), flush=True)
    print(json.dumps({"type": "step_finish", "sessionID": "ses_partial", "part": {
        "tokens": {"input": 123, "output": 45, "reasoning": 6, "cache": {"read": 7, "write": 0}},
        "cost": 0.01}}), flush=True)
    import time
    time.sleep(10)
    sys.exit(0)
if mode == "two_turn":
    if n == 1:
        (cwd / "out.txt").write_text("partial\n")
        text, rc = "partial attempt", 2
    else:
        (cwd / "out.txt").write_text("done\n")
elif mode == "lost_reply":
    (cwd / "out.txt").write_text("done\n")
    text, rc = "reply lost after write", 3
elif mode == "should_not_run":
    rc = 99
    text = ""
if text:
    print(json.dumps({"type": "text", "sessionID": "ses_fake", "part": {"text": text}}))
print(json.dumps({"type": "step_finish", "sessionID": "ses_fake", "part": {
    "tokens": {"input": 10, "output": 5, "reasoning": 0, "cache": {"read": 0, "write": 0}},
    "cost": 0}}, ))
sys.exit(rc)
''')
    p.chmod(0o755)
    return p


class EffectTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.task = Path(self._tmp.name)
        (self.task / "work").mkdir()
        self.target = self.task / "external.log"

    def tearDown(self):
        self._tmp.cleanup()

    def effect(self, key, command, reconcile=None):
        cmd = [sys.executable, str(EFFECT), "--task-dir", str(self.task),
               "--key", key]
        if reconcile is not None:
            cmd += ["--reconcile", reconcile]
        cmd += ["--"] + command
        p = run_cmd(cmd)
        try:
            out = json.loads(p.stdout.strip().splitlines()[-1]) if p.stdout.strip() else {}
        except ValueError:
            out = {}
        return p, out

    def append_cmd(self, text, rc=0):
        return [sys.executable, "-c",
                "import sys; open(sys.argv[1], 'a').write(sys.argv[2]); sys.exit(int(sys.argv[3]))",
                str(self.target), text + "\n", str(rc)]

    def ledger(self):
        return json.loads((self.task / "effects.json").read_text())

    def test_confirmed_replay_and_key_conflict(self):
        p, out = self.effect("send:1", self.append_cmd("one"))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(out["status"], "confirmed")
        self.assertEqual(self.target.read_text().count("one"), 1)

        p, out = self.effect("send:1", self.append_cmd("one"))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(out["replayed"])
        self.assertEqual(self.target.read_text().count("one"), 1)

        p, out = self.effect("send:1", self.append_cmd("two"))
        self.assertEqual(p.returncode, 2)
        self.assertIn("conflict", out["error"])
        self.assertEqual(self.target.read_text().count("one"), 1)
        self.assertNotIn("two", self.target.read_text())

    def test_outcome_unknown_refuses_retry_then_reconciles(self):
        mode = self.task / "work" / "mode"
        mode.write_text("unknown")
        reconcile = "m=$(cat mode); [ \"$m\" = applied ] && exit 0; [ \"$m\" = absent ] && exit 3; exit 5"

        p, out = self.effect("send:2", self.append_cmd("two", rc=7), reconcile)
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        self.assertEqual(out["status"], "outcome_unknown")
        self.assertEqual(self.target.read_text().count("two"), 1)

        # Still unknown: wrapper must refuse, not execute the command again.
        p, out = self.effect("send:2", self.append_cmd("two", rc=7), reconcile)
        self.assertEqual(p.returncode, 4)
        self.assertEqual(self.target.read_text().count("two"), 1)

        # Reconcile now confirms applied: no re-execution, status becomes confirmed.
        mode.write_text("applied")
        p, out = self.effect("send:2", self.append_cmd("two", rc=7), reconcile)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(out["status"], "confirmed")
        self.assertTrue(out["resolved_by_reconcile"])
        self.assertEqual(self.target.read_text().count("two"), 1)
        self.assertEqual(self.ledger()["operations"]["send:2"]["status"], "confirmed")

    def test_confirmed_absent_allows_safe_retry(self):
        mode = self.task / "work" / "mode"
        mode.write_text("absent")
        counter = self.task / "work" / "count"
        reconcile = "m=$(cat mode); [ \"$m\" = applied ] && exit 0; [ \"$m\" = absent ] && exit 3; exit 5"
        cmd = [sys.executable, "-c",
               "import sys; from pathlib import Path; c=Path(sys.argv[1]); n=int(c.read_text()) + 1 if c.exists() else 1; c.write_text(str(n)); "
               "sys.exit(7) if n == 1 else open(sys.argv[2], 'a').write('ok\\n')",
               str(counter), str(self.target)]
        p, out = self.effect("send:3", cmd, reconcile)
        self.assertEqual(p.returncode, 7, p.stdout + p.stderr)
        self.assertEqual(out["status"], "failed")
        self.assertFalse(self.target.exists())

        p, out = self.effect("send:3", cmd, reconcile)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(out["status"], "confirmed")
        self.assertEqual(counter.read_text(), "2")
        self.assertEqual(self.target.read_text().count("ok"), 1)

    def test_concurrent_same_key_executes_side_effect_once(self):
        cmd = [
            sys.executable, str(EFFECT), "--task-dir", str(self.task),
            "--key", "concurrent:1", "--", sys.executable, "-c",
            "import sys,time; open(sys.argv[1],'a').write(sys.argv[2]+'\\n'); time.sleep(0.3)",
            str(self.target), "once",
        ]
        procs = [subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True) for _ in range(4)]
        results = []
        for p in procs:
            out, err = p.communicate(timeout=15)
            self.assertEqual(p.returncode, 0, out + err)
            lines = [x for x in out.strip().splitlines() if x.strip()]
            results.append(json.loads(lines[-1]))
        self.assertEqual(self.target.read_text().splitlines(), ["once"])
        self.assertEqual(self.ledger()["operations"]["concurrent:1"]["attempts"], 1)
        self.assertEqual(sum(1 for r in results if r.get("replayed")), 3)
        self.assertTrue(all(r["status"] == "confirmed" for r in results))

    def test_outcome_unknown_without_reconcile_never_retries(self):
        p, out = self.effect("send:4", self.append_cmd("four", rc=9))
        self.assertEqual(p.returncode, 4)
        self.assertEqual(out["status"], "outcome_unknown")
        p, out = self.effect("send:4", self.append_cmd("four", rc=9))
        self.assertEqual(p.returncode, 4)
        self.assertEqual(self.target.read_text().count("four"), 1)
        self.assertEqual(self.ledger()["operations"]["send:4"]["attempts"], 1)


class RecoveryTests(unittest.TestCase):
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

    def test_ambiguous_turn_reconciles_before_next_attempt(self):
        p = self.harness("two_turn")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        st = self.state()
        self.assertEqual(st["status"], "success")
        self.assertEqual(st["attempt"], 2)
        self.assertIsNone(st["recovery"])
        self.assertIsNotNone(st["started_at"])
        self.assertEqual(st["deadline_at"], st["started_at"] + 60)
        evs = self.events()
        self.assertEqual(evs[0]["outcome"], "outcome_unknown")
        self.assertTrue(any(e.get("type") == "recovery" and e["outcome"] == "still_failing" for e in evs))
        self.assertEqual(self.counter.read_text(), "2")

    def test_retention_config_prunes_old_turn_logs(self):
        task = json.loads((self.task / "task.json").read_text())
        task["retention"] = {"keep_turns": 1, "keep_effect_logs": 10, "max_mb": 0}
        (self.task / "task.json").write_text(json.dumps(task))
        p = self.harness("two_turn")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        names = sorted(x.name for x in (self.task / "logs").iterdir())
        self.assertEqual(names, ["turn-002.stderr.log", "turn-002.stdout.jsonl"])
        self.assertTrue((self.task / "events.jsonl").exists())

    def test_total_deadline_stops_before_agent_call(self):
        task = json.loads((self.task / "task.json").read_text())
        task["budget"]["total_minutes"] = 0.1
        (self.task / "task.json").write_text(json.dumps(task))
        old = int(time.time()) - 100
        (self.task / "state.json").write_text(json.dumps({
            "status": "running", "attempt": 0, "session_id": None,
            "started_at": old,
            "tokens": {"input": 0, "output": 0, "reasoning": 0,
                       "cache_read": 0, "cache_write": 0, "cost": 0.0},
        }))
        p = self.harness("should_not_run")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        st = self.state()
        self.assertEqual(st["status"], "budget")
        self.assertEqual(st["stop_reason"], "time_budget_exceeded")
        self.assertEqual(st["started_at"], old)
        self.assertEqual(st["deadline_at"], old + 6)
        self.assertEqual(st["attempt"], 0)
        self.assertFalse(self.counter.exists(), "agent called after total deadline")
        ev = self.events()[-1]
        self.assertEqual(ev["type"], "stop")
        self.assertEqual(ev["reason"], "time_budget_exceeded")
        self.assertGreaterEqual(ev["elapsed_secs"], 100)

    def test_timeout_parses_partial_stdout_for_tokens(self):
        task = json.loads((self.task / "task.json").read_text())
        task["budget"].update({"attempts": 1, "minutes": 0.02})
        (self.task / "task.json").write_text(json.dumps(task))
        p = self.harness("timeout_partial")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        st = self.state()
        self.assertEqual(st["attempt"], 1)
        self.assertEqual(st["tokens"]["input"], 123)
        self.assertEqual(st["tokens"]["output"], 45)
        self.assertEqual(st["tokens"]["reasoning"], 6)
        self.assertEqual(st["tokens"]["cache_read"], 7)
        self.assertAlmostEqual(st["tokens"]["cost"], 0.01)
        ev = self.events()[0]
        self.assertTrue(ev["timed_out"])
        self.assertEqual(ev["rc"], 124)
        self.assertEqual(ev["session"], "ses_partial")
        self.assertEqual(ev["tokens"]["input"], 123)
        self.assertTrue(ev["log"].startswith("logs/turn-001"))
        self.assertTrue((self.task / ev["log"]).exists())

    def test_check_confirms_effect_even_when_reply_lost(self):
        p = self.harness("lost_reply")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        st = self.state()
        self.assertEqual(st["status"], "success")
        self.assertEqual(st["attempt"], 1)
        self.assertEqual(self.events()[0]["outcome"], "outcome_unknown")
        self.assertEqual(self.counter.read_text(), "1")

    def test_crash_mid_turn_recovers_without_agent_call(self):
        (self.task / "work" / "out.txt").write_text("done\n")
        (self.task / "state.json").write_text(json.dumps({
            "status": "running", "attempt": 1, "session_id": "ses_old",
            "confirmed": [], "rejected": [], "next": [], "unverified": [],
            "check_exit": 1, "check_hash": "old", "check_tail": "old",
            "tokens": {"input": 10, "output": 5, "reasoning": 0,
                       "cache_read": 0, "cache_write": 0, "cost": 0.0},
            "in_progress": {"attempt": 1, "started_at": 1},
        }))
        p = self.harness("should_not_run")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        st = self.state()
        self.assertEqual(st["status"], "success")
        self.assertEqual(st["attempt"], 1)
        self.assertIsNone(st["in_progress"])
        self.assertFalse(self.counter.exists(), "agent was called after recovery succeeded")
        evs = self.events()
        self.assertEqual(evs[0]["type"], "recovery_needed")
        self.assertTrue(any(e.get("type") == "recovery" and e["outcome"] == "success" for e in evs))

    def test_harness_reconciles_pending_effect_on_restart(self):
        target = self.task / "external.log"
        cmd = [sys.executable, "-c",
               "import sys; open(sys.argv[1], 'a').write('sent\\n'); sys.exit(7)",
               str(target)]
        p = run_cmd([sys.executable, str(EFFECT), "--task-dir", str(self.task),
                     "--key", "pr:create:1",
                     "--reconcile", "if [ -f applied.flag ]; then exit 0; else exit 5; fi",
                     "--"] + cmd)
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        self.assertEqual(target.read_text().count("sent"), 1)

        (self.task / "work" / "applied.flag").write_text("yes")
        (self.task / "work" / "out.txt").write_text("done\n")
        (self.task / "state.json").write_text(json.dumps({
            "status": "running", "attempt": 1, "session_id": "ses_old",
            "confirmed": [], "rejected": [], "next": [], "unverified": [],
            "check_exit": 1, "check_hash": "old", "check_tail": "old",
            "tokens": {"input": 10, "output": 5, "reasoning": 0,
                       "cache_read": 0, "cache_write": 0, "cost": 0.0},
            "in_progress": {"attempt": 1, "started_at": 1},
        }))
        p = self.harness("should_not_run")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(target.read_text().count("sent"), 1)
        ledger = json.loads((self.task / "effects.json").read_text())
        self.assertEqual(ledger["operations"]["pr:create:1"]["status"], "confirmed")
        evs = self.events()
        rec = [e for e in evs if e.get("type") == "recovery" and e["outcome"] == "success"]
        self.assertEqual(rec[0]["effects"][0]["result"], "applied")
        self.assertFalse(self.counter.exists())


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.task = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_prune_keeps_newest_turns_and_effect_logs(self):
        logs = self.task / "logs"; logs.mkdir()
        for i in range(1, 6):
            for suffix in ("stdout.jsonl", "stderr.log"):
                p = logs / f"turn-{i:03d}.{suffix}"
                p.write_text(f"turn {i}")
                os.utime(p, (1000 + i, 1000 + i))
        eff = self.task / "effect_logs"; eff.mkdir()
        for i in range(1, 6):
            p = eff / f"key-{i}.log"
            p.write_text(f"effect {i}")
            os.utime(p, (2000 + i, 2000 + i))
        events = self.task / "events.jsonl"
        events.write_text('{"keep":true}\n')

        removed = harness_run.prune_logs(
            self.task, keep_turns=2, keep_effect_logs=3, max_mb=0)
        self.assertEqual(sorted(x.name for x in logs.iterdir()), [
            "turn-004.stderr.log", "turn-004.stdout.jsonl",
            "turn-005.stderr.log", "turn-005.stdout.jsonl"])
        self.assertEqual(sorted(x.name for x in eff.iterdir()),
                         ["key-3.log", "key-4.log", "key-5.log"])
        self.assertEqual(len(removed), 8)
        self.assertEqual(events.read_text(), '{"keep":true}\n')

    def test_prune_max_mb_keeps_newest_file(self):
        logs = self.task / "logs"; logs.mkdir()
        old = logs / "old.bin"; old.write_bytes(b"x" * 1000)
        new = logs / "new.bin"; new.write_bytes(b"y" * 1000)
        os.utime(old, (1000, 1000))
        os.utime(new, (2000, 2000))
        harness_run.prune_logs(self.task, keep_turns=10,
                               keep_effect_logs=10, max_mb=0.001)
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())


class PromptTests(unittest.TestCase):
    def test_prompt_states_check_location_and_forbids_outside_search(self):
        task = {"objective": "x", "constraints": [], "acceptance": []}
        prompt = harness_run.build_prompt(task, harness_run.fresh_state(), "")
        self.assertIn("../checks.sh", prompt)
        self.assertIn("do not create, edit, or run it", prompt)
        self.assertIn("no `find /`", prompt)
        self.assertIn("it is harness-owned", prompt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
