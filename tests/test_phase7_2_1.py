#!/usr/bin/env python3
"""Phase 7.2.1: model non-streaming tidak boleh membuat harness buta.

- Preflight probe streaming sekali per model, dicache di lokasi persisten di
  dalam /root/harness (.cache/streaming_probe.json), cache lama dari
  /tmp/opencode/streaming_probe.json termigrasi, tidak di-probe ulang tiap run.
- Model non-streaming degradasi jujur; run tanpa token event berstatus
  token_unknown (bukan 0), dikecualikan dari token/sukses, jumlahnya disebut.
- Run yang sukses tapi tanpa event token: status tetap success, token
  ditandai unknown, dikecualikan dari token/sukses, jumlahnya disebut di
  laporan bench.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / "run.py"
BENCH = ROOT / "bench.py"
sys.path.insert(0, str(ROOT))
import run as harness_run  # noqa: E402


def run_cmd(cmd, env=None, timeout=30):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)


def make_task(tmp):
    d = Path(tmp) / "tasks" / "ns-test"
    (d / "work").mkdir(parents=True, exist_ok=True)
    task_obj = {
        "id": "ns-test", "agent": "min",
        "objective": "Create out.txt containing done",
        "constraints": ["Only create or edit files inside work/"],
        "acceptance": ["checks.sh exits 0"],
        "budget": {"attempts": 2, "tokens": 40000, "stall": 2, "minutes": 1},
    }
    (d / "task.json").write_text(json.dumps(task_obj))
    (d / "checks.sh").write_text(
        '#!/usr/bin/env bash\nset -u\ntest -f out.txt && [ "$(cat out.txt)" = "done" ]\n')
    return d


class NonStreamingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_non_streaming_turn_is_token_unknown(self):
        fake = self.tmp / "fake-ns"
        fake.write_text(r'''#!/usr/bin/env python3
import json, sys
# Hanya teks, TANPA step_finish (non-streaming); tidak buat out.txt agar checks gagal.
print(json.dumps({"type":"text","sessionID":"ses_ns","part":{"text":"working"}}), flush=True)
sys.exit(0)
''')
        fake.chmod(0o755)
        task = make_task(self.tmp)
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(fake)
        p = run_cmd([sys.executable, str(RUN), str(task)], env=env, timeout=30)
        st = json.loads((task / "state.json").read_text())
        self.assertEqual(st["status"], "token_unknown", st)
        self.assertIn("token", st.get("stop_reason", ""))
        self.assertGreaterEqual(int(st.get("turns_without_token", 0)), 1)
        self.assertFalse(st.get("any_token_event"))
        tok = st.get("tokens", {})
        self.assertEqual(tok.get("input", 0), 0)
        self.assertEqual(tok.get("output", 0), 0)
        evs = [json.loads(x) for x in (task / "events.jsonl").read_text().splitlines()]
        self.assertTrue(any(e.get("type") == "stop" and e.get("status") == "token_unknown"
                            for e in evs))

    def test_streaming_probe_cached_once_per_model(self):
        counter = self.tmp / "pc.txt"
        counter.write_text("0")
        real_run = harness_run.subprocess.run

        def counting_run(*a, **k):
            n = int(counter.read_text()) + 1
            counter.write_text(str(n))

            class CP:
                stdout = json.dumps({"type": "step_finish", "sessionID": "s",
                                     "part": {"tokens": {"input": 5, "output": 0,
                                     "reasoning": 0, "cache": {"read": 0, "write": 0}},
                                     "cost": 0}}) + "\n"
                returncode = 0
            return CP()

        harness_run.subprocess.run = counting_run
        harness_run.STREAMING_PROBE_FILE = self.tmp / "probe.json"
        try:
            r1 = harness_run.probe_streaming("model-x")
            r2 = harness_run.probe_streaming("model-x")
            self.assertEqual(int(counter.read_text()), 1, "model tidak boleh di-probe ulang")
            self.assertTrue(r1)
            self.assertTrue(r2)
            cache = json.loads(harness_run.STREAMING_PROBE_FILE.read_text())
            self.assertTrue(cache["model-x"]["streaming"])
            self.assertEqual(cache["model-x"]["token_events"], 1)
        finally:
            harness_run.subprocess.run = real_run

    def test_streaming_probe_non_streaming_returns_false(self):
        counter = self.tmp / "pc2.txt"
        counter.write_text("0")
        real_run = harness_run.subprocess.run

        def counting_run(*a, **k):
            n = int(counter.read_text()) + 1
            counter.write_text(str(n))

            class CP:
                stdout = json.dumps({"type": "text", "sessionID": "s",
                                     "part": {"text": "hi"}}) + "\n"
                returncode = 0
            return CP()

        harness_run.subprocess.run = counting_run
        harness_run.STREAMING_PROBE_FILE = self.tmp / "probe2.json"
        try:
            self.assertFalse(harness_run.probe_streaming("model-y"))
            cache = json.loads(harness_run.STREAMING_PROBE_FILE.read_text())
            self.assertFalse(cache["model-y"]["streaming"])
            self.assertEqual(cache["model-y"]["token_events"], 0)
        finally:
            harness_run.subprocess.run = real_run

    def test_token_unknown_excluded_from_token_per_success_in_bench(self):
        fake = self.tmp / "fake-ns-bench"
        fake.write_text(r'''#!/usr/bin/env python3
import json, sys
print(json.dumps({"type":"text","sessionID":"ses","part":{"text":"working"}}), flush=True)
sys.exit(0)
''')
        fake.chmod(0o755)
        task = make_task(self.tmp)
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(fake)
        out_file = self.tmp / "result.json"
        p = run_cmd([sys.executable, str(BENCH), str(Path(task).parent), "--runs", "1",
                     "--json", "--out", str(out_file)], env=env, timeout=60)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = json.loads(p.stdout)
        t = out["tasks"][0]
        self.assertEqual(t["harness"]["pass_at_1"], 0.0)
        self.assertEqual(t["harness"]["failure_taxonomy"]["token_unknown"], 1)
        self.assertIsNone(t["harness"]["tokens_per_success"])

    def test_streaming_probe_persistent_location_and_migration(self):
        new_file = self.tmp / "cache" / "streaming_probe.json"
        harness_run.STREAMING_PROBE_FILE = new_file
        try:
            cache = harness_run.load_streaming_cache()
            self.assertTrue(new_file.exists(),
                            "cache baru harus dibuat di .cache di dalam harness")
            legacy = json.loads(Path("/tmp/opencode/streaming_probe.json").read_text())
            if legacy:
                self.assertEqual(cache, legacy, "isi cache lama harus termigrasi")
                self.assertIn("kgw/nvidia/nemotron-3.5-super-vl:free", cache)
            # Panggilan ulang baca dari berkas baru (tidak menimpa cache baru).
            cache2 = harness_run.load_streaming_cache()
            self.assertEqual(cache2, cache)
        finally:
            harness_run.STREAMING_PROBE_FILE = Path("/tmp/opencode") / "streaming_probe.json"

    def test_success_without_token_event_stays_success_tokens_unknown(self):
        fake = self.tmp / "fake-ns-success"
        fake.write_text(r'''#!/usr/bin/env python3
import json, sys
from pathlib import Path
# Non-streaming: teks saja, tanpa step_finish, tapi task selesai (checks lolos).
(Path.cwd() / "out.txt").write_text("done\n")
print(json.dumps({"type":"text","sessionID":"ses_ns_success",
                  "part":{"text":"done"}}), flush=True)
sys.exit(0)
''')
        fake.chmod(0o755)
        task = make_task(self.tmp)
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(fake)
        p = run_cmd([sys.executable, str(RUN), str(task)], env=env, timeout=30)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        st = json.loads((task / "state.json").read_text())
        self.assertEqual(st["status"], "success", st)
        self.assertTrue(st.get("tokens_unknown"), st)
        self.assertGreaterEqual(int(st.get("turns_without_token", 0)), 1)
        self.assertFalse(st.get("any_token_event"))
        self.assertIn("token", st.get("stop_reason", ""))

    def test_bench_excludes_token_unknown_success_from_token_per_success(self):
        fake = self.tmp / "fake-ns-bench-success"
        fake.write_text(r'''#!/usr/bin/env python3
import json, sys
from pathlib import Path
(Path.cwd() / "out.txt").write_text("done\n")
print(json.dumps({"type":"text","sessionID":"ses","part":{"text":"done"}}), flush=True)
sys.exit(0)
''')
        fake.chmod(0o755)
        task = make_task(self.tmp)
        env = os.environ.copy()
        env["HARNESS_OPENCODE"] = str(fake)
        out_file = self.tmp / "result-ns-success.json"
        p = run_cmd([sys.executable, str(BENCH), str(Path(task).parent), "--runs", "1",
                     "--json", "--out", str(out_file)], env=env, timeout=60)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = json.loads(p.stdout)
        t = out["tasks"][0]
        self.assertEqual(t["harness"]["pass_at_1"], 1.0)
        self.assertEqual(t["harness"]["token_unknown_success"], 1)
        self.assertIsNone(t["harness"]["tokens_per_success"])
        self.assertEqual(t["harness"]["failure_taxonomy"]["token_unknown"], 0)
        self.assertEqual(out["summary"]["harness_token_unknown_success"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
