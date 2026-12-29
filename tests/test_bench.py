#!/usr/bin/env python3
"""Phase 7 Gate 0 tests: bench.py multi-run, result JSON, failure taxonomy, compare."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "bench.py"


def make_fake(tmp):
    p = Path(tmp) / "fake-opencode"
    p.write_text(r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

counter = Path(os.environ["FAKE_COUNTER"])
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
mode = os.environ.get("FAKE_MODE", "good")
if mode == "good":
    (Path.cwd() / "out.txt").write_text("done\n")
    text = "done"
else:
    (Path.cwd() / "out.txt").write_text("wrong\n")
    text = "attempted"
print(json.dumps({"type": "text", "sessionID": "ses_fake", "part": {"text": text}}))
print(json.dumps({"type": "step_finish", "sessionID": "ses_fake", "part": {
    "tokens": {"input": 20, "output": 5, "reasoning": 0,
               "cache": {"read": 15, "write": 2}}, "cost": 0}}))
sys.exit(0)
''')
    p.chmod(0o755)
    return p


def make_task(tmp):
    d = Path(tmp) / "tasks" / "t1"
    (d / "work").mkdir(parents=True, exist_ok=True)
    (d / "task.json").write_text(json.dumps({
        "id": "t1",
        "agent": "min",
        "objective": "Create out.txt containing done",
        "constraints": ["Only create or edit files inside work/"],
        "acceptance": ["checks.sh exits 0"],
        "budget": {"attempts": 2, "tokens": 40000, "stall": 2, "minutes": 2},
        "delivery": "work/out.txt",
    }))
    (d / "checks.sh").write_text(
        '#!/usr/bin/env bash\nset -u\n'
        'test -f out.txt && [ "$(tr -d \'[:space:]\' < out.txt)" = "done" ]\n'
    )
    return d.parent


class BenchTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.fake = make_fake(self.tmp)
        self.counter = self.tmp / "calls"
        self.tasks = make_task(self.tmp)
        self.env = os.environ.copy()
        self.env["HARNESS_OPENCODE"] = str(self.fake)
        self.env["FAKE_COUNTER"] = str(self.counter)

    def tearDown(self):
        self._tmp.cleanup()

    def bench(self, *args, env=None):
        return subprocess.run(
            [sys.executable, str(BENCH), *args],
            env=env or self.env, capture_output=True, text=True, timeout=120,
        )

    def test_runs_json_saved_and_aggregates(self):
        out_file = self.tmp / "result.json"
        p = self.bench(str(self.tasks), "--runs", "2", "--json", "--out", str(out_file))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = json.loads(p.stdout)
        self.assertTrue(out_file.exists())
        saved = json.loads(out_file.read_text())
        self.assertEqual(saved["runs_per_task"], 2)
        t = out["tasks"][0]
        self.assertEqual(t["runs"], 2)
        self.assertEqual(t["harness"]["pass_at_1"], 1.0)
        self.assertEqual(t["baseline"]["pass_at_1"], 1.0)
        self.assertEqual(t["harness"]["median_tokens"], 42)
        self.assertEqual(t["harness"]["mean_tokens"], 42)
        # nested cache.read/write parsed for baseline too
        self.assertEqual(t["baseline"]["cache_read_ratio"], round(15 / 42, 4))
        self.assertEqual(out["summary"]["harness_pass_at_1"], 1.0)
        self.assertEqual(int(self.counter.read_text()), 4)

    def test_failure_taxonomy(self):
        env = dict(self.env)
        env["FAKE_MODE"] = "bad"
        out_file = self.tmp / "bad.json"
        p = self.bench(str(self.tasks), "--runs", "1", "--json", "--out", str(out_file),
                       env=env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = json.loads(p.stdout)
        t = out["tasks"][0]
        self.assertEqual(t["harness"]["pass_at_1"], 0.0)
        self.assertEqual(t["harness"]["failure_taxonomy"]["budget"], 1)
        self.assertEqual(t["baseline"]["failure_taxonomy"]["check"], 1)

    def test_compare_two_saved_without_rerun(self):
        a = self.tmp / "a.json"
        b = self.tmp / "b.json"
        p1 = self.bench(str(self.tasks), "--runs", "1", "--json", "--out", str(a))
        self.assertEqual(p1.returncode, 0, p1.stdout + p1.stderr)
        p2 = self.bench(str(self.tasks), "--runs", "1", "--json", "--out", str(b))
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
        calls_before = int(self.counter.read_text())
        p = self.bench("--compare", str(a), str(b), "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        cmp = json.loads(p.stdout)
        self.assertTrue(cmp["compare"])
        self.assertEqual(cmp["summary"]["harness"]["pass_at_1"]["delta"], 0.0)
        self.assertEqual(int(self.counter.read_text()), calls_before)

    def test_compare_one_runs_then_compares(self):
        old = self.tmp / "old.json"
        self.bench(str(self.tasks), "--runs", "1", "--json", "--out", str(old))
        new_out = self.tmp / "new.json"
        p = self.bench(str(self.tasks), "--runs", "1", "--json",
                       "--compare", str(old), "--out", str(new_out))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        cmp = json.loads(p.stdout)
        self.assertTrue(cmp["compare"])
        self.assertTrue(new_out.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
