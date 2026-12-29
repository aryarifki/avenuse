#!/usr/bin/env python3
"""Tests for evolve.py: fan-out drafts, deterministic eval, archive, tuning."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVOLVE = ROOT / "evolve.py"


def make_fake(tmp):
    p = Path(tmp) / "fake-opencode"
    p.write_text(r'''#!/usr/bin/env python3
import fcntl, json, os, sys
from pathlib import Path
prompt = sys.argv[-1]
counter = Path(os.environ["FAKE_COUNTER"])
with open(counter, "a+") as cf:
    fcntl.flock(cf, fcntl.LOCK_EX)
    cf.seek(0)
    raw = cf.read()
    n = int(raw) + 1 if raw.strip() else 1
    cf.seek(0); cf.truncate(); cf.write(str(n))
    fcntl.flock(cf, fcntl.LOCK_UN)
if prompt.startswith("Summarize guidance"):
    text = "guidance: keep the solution minimal"
else:
    (Path.cwd() / "solution.txt").write_text(f"attempt {n}\n")
    text = f"candidate {n} solution written"
print(json.dumps({"type": "text", "sessionID": "ses_fake", "part": {"text": text}}))
print(json.dumps({"type": "step_finish", "sessionID": "ses_fake", "part": {
    "tokens": {"input": 10, "output": 5, "reasoning": 0,
               "cache": {"read": 0, "write": 0}}, "cost": 0}}))
sys.exit(0)
''')
    p.chmod(0o755)
    return p


def make_spec(dirpath):
    d = Path(dirpath)
    d.mkdir(parents=True, exist_ok=True)
    (d / "evolve.json").write_text(json.dumps({
        "id": "test-search",
        "objective": "Produce a file solution.txt in the current directory",
        "constraints": ["Standard library only"],
        "check": "test -f solution.txt",
        "drafts": 2,
        "rounds": 2,
        "timeout": 30,
    }))
    return d


class EvolveTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.spec = make_spec(self.tmp / "spec")
        self.fake = make_fake(self.tmp)
        self.counter = self.tmp / "calls"

    def tearDown(self):
        self._tmp.cleanup()

    def evolve(self):
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(self.fake)
        env["FAKE_COUNTER"] = str(self.counter)
        return subprocess.run([sys.executable, str(EVOLVE), str(self.spec), "--json"],
                              env=env, capture_output=True, text=True, timeout=60)

    def test_rounds_fanout_archive_and_tuning(self):
        p = self.evolve()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["final_rounds"], 2)
        self.assertEqual(out["best_score"], 1.0)
        lines = [json.loads(l) for l in
                 (self.spec / "archive.jsonl").read_text().splitlines()]
        cands = [l for l in lines if l["type"] == "candidate"]
        rounds = [l for l in lines if l["type"] == "round"]
        # Round 1: 2 drafts (spec). Score improves -> drafts tuned to 3 for round 2.
        self.assertEqual(len(cands), 5)
        self.assertEqual([rl["drafts"] for rl in rounds], [2, 3])
        self.assertEqual(len(rounds), 2)
        self.assertTrue(all(c["exit"] == 0 and c["score"] == 1.0 for c in cands))
        for rl in rounds:
            self.assertIn(rl["chosen_draft"], (1, 2))
            self.assertTrue(rl["guidance"])
        state = json.loads((self.spec / "state.json").read_text())
        self.assertEqual(len(state["tuning"]), 2)  # ONE param tuned per round
        for t in state["tuning"]:
            self.assertEqual(t["param"], "drafts")
            self.assertEqual(abs(t["new"] - t["old"]), 1)
        # Every candidate wrote into its own work dir.
        for name in ("r1d1", "r1d2", "r2d1", "r2d2", "r2d3"):
            self.assertTrue((self.spec / "candidates" / name / "work" /
                             "solution.txt").exists())

    def test_rerun_after_completion_is_noop(self):
        self.evolve()
        before = (self.spec / "archive.jsonl").read_text()
        p = self.evolve()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual((self.spec / "archive.jsonl").read_text(), before)


def make_fake2(tmp, responses):
    """fake-opencode yang respons-nya dikontrol per panggilan.

    responses: list dict {text, opencode_rc, metric, tokens_in, tokens_out}.
    Panggilan N mengunakan responses[(N-1) % len]. Tulis metric.txt agar
    `check = cat metric.txt` menghasilkan metrik yang dapat di-parse.
    """
    p = Path(tmp) / "fake-opencode"
    p.write_text(r'''#!/usr/bin/env python3
import fcntl, json, os, sys
from pathlib import Path
prompt = sys.argv[-1]
counter = Path(os.environ["FAKE_COUNTER"])
with open(counter, "a+") as cf:
    fcntl.flock(cf, fcntl.LOCK_EX)
    cf.seek(0)
    raw = cf.read()
    n = int(raw) + 1 if raw.strip() else 1
    cf.seek(0); cf.truncate(); cf.write(str(n))
    fcntl.flock(cf, fcntl.LOCK_UN)
responses = json.loads(os.environ["FAKE_RESPONSES"])
r = responses[(n - 1) % len(responses)]
(Path.cwd() / "metric.txt").write_text(str(r.get("metric", "")))
(Path.cwd() / "solution.txt").write_text(f"attempt {n}\n")
print(r.get("text", f"candidate {n}"))
print(json.dumps({"type": "step_finish", "sessionID": "ses_fake", "part": {
    "tokens": {"input": int(r.get("tokens_in", 10)), "output": int(r.get("tokens_out", 5)),
               "reasoning": 0, "cache": {"read": 0, "write": 0}}, "cost": 0}}))
sys.exit(int(r.get("opencode_rc", 0)))
''')
    p.chmod(0o755)
    return p


def make_spec2(d, **kw):
    d.mkdir(parents=True, exist_ok=True)
    base = {
        "id": "v2-test", "objective": "write solution.txt",
        "constraints": ["stdlib only"], "check": "cat metric.txt",
        "drafts": 2, "rounds": 2, "timeout": 30,
    }
    base.update(kw)
    (d / "evolve.json").write_text(json.dumps(base))
    return d


class EvolveV2Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def evolve(self, spec, responses, extra_env=None):
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(make_fake2(self.tmp, responses))
        env["FAKE_COUNTER"] = str(self.tmp / "calls")
        env["FAKE_RESPONSES"] = json.dumps(responses)
        if extra_env:
            env.update(extra_env)
        return subprocess.run([sys.executable, str(EVOLVE), str(spec), "--json"],
                              env=env, capture_output=True, text=True, timeout=60)

    def test_metric_continuous_max(self):
        spec = make_spec2(self.tmp / "spec", metric="last_number", direction="max")
        # Putar 1: 2 drafts (metrik 10,20, skala naik -> drafts dituning 2->3).
        # Putar 2: 3 drafts (metrik 40,50,60). Best = 60, 5 kandidat.
        responses = [{"text": f"c{n}", "metric": m} for n, m in
                     enumerate([10, 20, 30, 40, 50, 60, 10], 1)]
        p = self.evolve(spec, responses)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["best_score"], 60)
        self.assertEqual(out["best"]["metric"], 60)
        lines = [json.loads(l) for l in (spec / "archive.jsonl").read_text().splitlines()]
        cands = [l for l in lines if l["type"] == "candidate"]
        self.assertEqual(len(cands), 5)
        self.assertTrue(all(c["exit"] == 0 and c["score"] == c["metric"] for c in cands))

    def test_direction_min_flips_score(self):
        spec = make_spec2(self.tmp / "spec", metric="last_number", direction="min")
        responses = [{"text": f"c{n}", "metric": m} for n, m in
                     enumerate([10, 20, 30, 40, 50, 60, 10], 1)]
        p = self.evolve(spec, responses)
        out = json.loads(p.stdout)
        # Skor = -metrik; tertinggi (lebih baik) = -10 dari metrik 10.
        self.assertEqual(out["best_score"], -10)
        self.assertEqual(out["best"]["metric"], 10)

    def test_dedupe_collapses_identical_candidates(self):
        spec = make_spec2(self.tmp / "spec", drafts=2, rounds=1)
        responses = [{"text": "identical", "metric": 5}] * 4
        p = self.evolve(spec, responses)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        lines = [json.loads(l) for l in (spec / "archive.jsonl").read_text().splitlines()]
        cands = [l for l in lines if l["type"] == "candidate"]
        rounds = [l for l in lines if l["type"] == "round"]
        self.assertEqual(len(cands), 1)  # duplikat hash dicatati sekali
        self.assertEqual(rounds[0]["total"], 2)
        self.assertEqual(rounds[0]["unique"], 1)

    def test_token_budget_stops(self):
        spec = make_spec2(self.tmp / "spec", drafts=2, rounds=3, tokens=30)
        responses = [{"text": f"c{i}"} for i in range(8)]
        p = self.evolve(spec, responses)
        out = json.loads(p.stdout)
        # Putar 1: 2 drafts x 15 + summarizer 15 = 45 token. Putar 2 tidak dimulai.
        self.assertEqual(out["final_rounds"], 1)
        self.assertEqual(out["stop_reason"], "tokens")
        self.assertEqual(out["tokens_used"], 45)

    def test_patience_stops_on_flat_score(self):
        spec = make_spec2(self.tmp / "spec", drafts=1, rounds=3,
                          rounds_patience=1)
        responses = [{"text": f"c{i}", "metric": 5} for i in range(8)]
        p = self.evolve(spec, responses)
        out = json.loads(p.stdout)
        self.assertEqual(out["final_rounds"], 2)
        self.assertEqual(out["stop_reason"], "patience")


if __name__ == "__main__":
    unittest.main(verbosity=2)