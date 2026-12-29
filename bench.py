#!/usr/bin/env python3
"""Benchmark harness (run.py) vs baseline (opencode directly).

For each task dir (task.json + checks.sh + work/):
- harness: fresh copy, run run.py, read report.py --json.
- baseline: fresh copy, run opencode directly with objective prompt, then
  run checks.sh manually to decide pass/fail; parse opencode tokens.

Compatible with the original usage:
  python3 bench.py [TASKS_DIR] [--json]

Upgraded (Phase 7 Gate 0):
  python3 bench.py [TASKS_DIR] [--runs N] [--json] [--out FILE]
  python3 bench.py --compare OLD.json NEW.json [--json]   # compare saved results
  python3 bench.py [TASKS_DIR] --runs N --compare OLD.json  # run, then compare

Results are saved to bench_results/<timestamp>.json by default (override with
--out or BENCH_RESULTS_DIR). Per-task summary: pass@1, median/mean tokens,
median/mean wall time, cache_read ratio, failure taxonomy
(budget, stall, contract, timeout, rc, check, token_unknown),
token_unknown_success (sukses tanpa event token, diabaikan tokens_per_success).
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUN = ROOT / "run.py"
REPORT = ROOT / "report.py"
OPENCODE = os.environ.get("HARNESS_OPENCODE", "/root/.opencode/bin/opencode")
TOKEN_KEYS = ("input", "output", "reasoning", "cache_read", "cache_write")
FAILURE_TYPES = ("budget", "stall", "contract", "timeout", "rc", "check",
                 "token_unknown")
BUDGET_STOPS = {
    "time_budget_exceeded", "token_budget_exceeded",
    "turn_token_budget_exceeded", "attempts_exhausted",
}
SCHEMA = 2


def parse_stream(stdout):
    text, session, tokens = [], None, {k: 0 for k in TOKEN_KEYS}
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        session = ev.get("sessionID") or session
        part = ev.get("part") or {}
        if ev.get("type") == "text" and part.get("text"):
            text.append(part["text"])
        if ev.get("type") == "step_finish":
            t = part.get("tokens") or {}
            for k in ("input", "output", "reasoning"):
                tokens[k] += int(t.get(k, 0) or 0)
            cache = t.get("cache") if isinstance(t.get("cache"), dict) else {}
            tokens["cache_read"] += int(cache.get("read", t.get("cache_read", 0)) or 0)
            tokens["cache_write"] += int(cache.get("write", t.get("cache_write", 0)) or 0)
    return "\n".join(text), session, tokens


def fresh_copy(src, dst):
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def run_harness(task_src, workdir):
    fresh_copy(task_src, workdir)
    t0 = time.time()
    timed_out = False
    try:
        p = subprocess.run(
            [sys.executable, str(RUN), str(workdir)],
            capture_output=True, text=True, timeout=300,
        )
        rc, stderr = p.returncode, p.stderr or ""
    except subprocess.TimeoutExpired as e:
        timed_out = True
        rc = 124
        stderr = (e.stderr or "") if isinstance(e.stderr, str) else ""
    elapsed = round(time.time() - t0, 2)
    r = subprocess.run(
        [sys.executable, str(REPORT), str(workdir), "--json"],
        capture_output=True, text=True,
    )
    try:
        rep = json.loads(r.stdout) if r.stdout.strip() else {}
    except ValueError:
        rep = {}
    tok = {k: int((rep.get("tokens") or {}).get(k, 0) or 0) for k in TOKEN_KEYS}
    total = rep.get("total_tokens", sum(tok.values()))
    state = {}
    try:
        state = json.loads((workdir / "state.json").read_text())
    except (OSError, ValueError):
        state = {}
    rec = {
        "rc": rc,
        "status": rep.get("status"),
        "stop_reason": rep.get("stop_reason"),
        "attempts": rep.get("attempts"),
        "tokens": tok,
        "total_tokens": int(total),
        "cache_read": tok["cache_read"],
        "cache_write": tok["cache_write"],
        "elapsed": elapsed,
        "timeouts": rep.get("timeouts"),
        "check_exit": state.get("check_exit"),
        "timed_out": timed_out,
        "passed": rep.get("status") == "success",
        "stderr_tail": stderr.strip()[-300:],
        "tokens_unknown": bool(state.get("tokens_unknown")),
        "turns_without_token": int(state.get("turns_without_token", 0) or 0),
    }
    rec["failure"] = classify_harness(rec, rep)
    return rec


def classify_harness(rec, rep):
    if rec.get("passed"):
        return None
    if rec.get("timed_out"):
        return "timeout"
    stop = rec.get("stop_reason") or ""
    status = rec.get("status") or ""
    if stop == "token_unknown" or status == "token_unknown":
        return "token_unknown"
    status = rec.get("status") or ""
    if stop in BUDGET_STOPS or status == "budget":
        return "budget"
    if stop == "stall_limit_reached" or status == "stall":
        return "stall"
    if "contract" in stop or "contract" in status or "policy" in stop:
        return "contract"
    if rec.get("timeouts"):
        return "timeout"
    turns = rep.get("turns") or []
    last_rc = turns[-1].get("rc") if turns else None
    check_exit = rec.get("check_exit")
    if check_exit not in (0, None):
        return "check"
    if last_rc not in (0, None):
        return "rc"
    return "check"


def baseline_prompt(task):
    bullets = lambda xs: "\n".join(f"- {x}" for x in xs) if xs else "-"
    return f"""You are an autonomous agent executing one task.

OBJECTIVE
{task['objective']}

CONSTRAINTS
{bullets(task.get('constraints', []))}

ACCEPTANCE
{bullets(task.get('acceptance', []))}

RULES
- Work only in the current directory (work/). Create files there.
- Do not modify checks.sh or task.json.
- Do one coherent step, then finish with a short YAML block:
  confirmed / rejected / next / unverified (one item per line).
"""


def run_baseline(task_src, workdir):
    fresh_copy(task_src, workdir)
    work = workdir / "work"
    work.mkdir(exist_ok=True)
    task = json.loads((workdir / "task.json").read_text())
    prompt = baseline_prompt(task)
    t0 = time.time()
    timed_out = False
    try:
        p = subprocess.run(
            [OPENCODE, "run", "--standalone", "--format", "json",
             "--title", task.get("id", workdir.name), prompt],
            cwd=work, capture_output=True, text=True, timeout=300,
        )
        rc, stdout, stderr = p.returncode, p.stdout or "", p.stderr or ""
    except subprocess.TimeoutExpired as e:
        timed_out = True
        rc = 124
        stdout = e.stdout if isinstance(e.stdout, str) else ""
        stderr = e.stderr if isinstance(e.stderr, str) else ""
    elapsed = round(time.time() - t0, 2)
    _, _, tokens = parse_stream(stdout)
    total = sum(tokens[k] for k in TOKEN_KEYS)
    check_exit = None
    if timed_out:
        passed = False
    else:
        try:
            c = subprocess.run(
                ["bash", str(workdir / "checks.sh")], cwd=work,
                capture_output=True, text=True, timeout=120,
            )
            check_exit = c.returncode
        except subprocess.TimeoutExpired:
            check_exit = 124
        passed = check_exit == 0
    rec = {
        "rc": rc,
        "passed": passed,
        "check_exit": check_exit,
        "tokens": tokens,
        "total_tokens": int(total),
        "cache_read": int(tokens.get("cache_read", 0) or 0),
        "cache_write": int(tokens.get("cache_write", 0) or 0),
        "elapsed": elapsed,
        "timed_out": timed_out,
        "stderr_tail": stderr.strip()[-300:],
    }
    rec["failure"] = classify_baseline(rec)
    return rec


def classify_baseline(rec):
    if rec.get("passed"):
        return None
    if rec.get("timed_out"):
        return "timeout"
    if rec.get("check_exit") not in (0, None):
        return "check"
    if rec.get("rc") not in (0, None):
        return "rc"
    return "check"


def median(xs):
    return round(float(statistics.median(xs)), 2) if xs else 0


def mean(xs):
    return round(float(statistics.fmean(xs)), 2) if xs else 0


def aggregate(runs):
    n = len(runs)
    passed = sum(1 for r in runs if r.get("passed"))
    totals = [int(r.get("total_tokens", 0) or 0) for r in runs]
    times = [float(r.get("elapsed", 0.0) or 0.0) for r in runs]
    cache_read = sum(int(r.get("cache_read", 0) or 0) for r in runs)
    total_sum = sum(totals)
    taxonomy = {k: 0 for k in FAILURE_TYPES}
    for r in runs:
        f = r.get("failure")
        if f:
            taxonomy[f] = taxonomy.get(f, 0) + 1
    success_tokens = [int(r.get("total_tokens", 0) or 0)
                      for r in runs if r.get("passed") and not r.get("tokens_unknown")]
    token_unknown_success = sum(1 for r in runs
                                if r.get("passed") and r.get("tokens_unknown"))
    return {
        "runs": n,
        "passed_runs": passed,
        "pass_at_1": round(passed / n, 4) if n else 0.0,
        "median_tokens": median(totals),
        "mean_tokens": mean(totals),
        "total_tokens": total_sum,
        "median_elapsed": median(times),
        "mean_elapsed": mean(times),
        "cache_read_ratio": round(cache_read / total_sum, 4) if total_sum else 0.0,
        "tokens_per_success": (round(mean(success_tokens), 2)
                               if success_tokens else None),
        "token_unknown_success": token_unknown_success,
        "failure_taxonomy": taxonomy,
    }


def aggregate_task(name, harness_runs, baseline_runs):
    h = aggregate(harness_runs)
    b = aggregate(baseline_runs)
    return {
        "name": name,
        "runs": len(harness_runs),
        "harness": h,
        "baseline": b,
        "delta": {
            "pass_at_1": round(h["pass_at_1"] - b["pass_at_1"], 4),
            "median_tokens": round(h["median_tokens"] - b["median_tokens"], 2),
            "mean_tokens": round(h["mean_tokens"] - b["mean_tokens"], 2),
            "median_elapsed": round(h["median_elapsed"] - b["median_elapsed"], 2),
            "cache_read_ratio": round(h["cache_read_ratio"] - b["cache_read_ratio"], 4),
        },
        "samples": [
            {"harness": hr, "baseline": br,
             "delta_tokens": hr["total_tokens"] - br["total_tokens"],
             "delta_elapsed": round(hr["elapsed"] - br["elapsed"], 2)}
            for hr, br in zip(harness_runs, baseline_runs)
        ],
    }


def aggregate_all(tasks):
    out = {}
    for mode in ("harness", "baseline"):
        pass_at_1 = (round(statistics.fmean([t[mode]["pass_at_1"] for t in tasks]), 4)
                     if tasks else 0.0)
        med_tokens = median([t[mode]["median_tokens"] for t in tasks])
        mean_tokens = mean([t[mode]["mean_tokens"] for t in tasks])
        med_elapsed = median([t[mode]["median_elapsed"] for t in tasks])
        total_tokens = sum(t[mode]["total_tokens"] for t in tasks)
        cache_read = sum(
            t[mode]["cache_read_ratio"] * t[mode]["total_tokens"] for t in tasks
        )
        taxonomy = {k: 0 for k in FAILURE_TYPES}
        for t in tasks:
            for k, v in t[mode]["failure_taxonomy"].items():
                taxonomy[k] = taxonomy.get(k, 0) + v
        succ = [t[mode]["tokens_per_success"] for t in tasks
                if t[mode]["tokens_per_success"] is not None]
        tok_unk_succ = sum(t[mode].get("token_unknown_success", 0) for t in tasks)
        out[mode] = {
            "pass_at_1": pass_at_1,
            "median_tokens": med_tokens,
            "mean_tokens": mean_tokens,
            "total_tokens": total_tokens,
            "median_elapsed": med_elapsed,
            "cache_read_ratio": (round(cache_read / total_tokens, 4)
                                 if total_tokens else 0.0),
            "tokens_per_success": round(mean(succ), 2) if succ else None,
            "token_unknown_success": tok_unk_succ,
            "failure_taxonomy": taxonomy,
        }
    return {
        "tasks": len(tasks),
        "harness_pass_at_1": out["harness"]["pass_at_1"],
        "baseline_pass_at_1": out["baseline"]["pass_at_1"],
        "harness_median_tokens": out["harness"]["median_tokens"],
        "baseline_median_tokens": out["baseline"]["median_tokens"],
        "harness_mean_tokens": out["harness"]["mean_tokens"],
        "baseline_mean_tokens": out["baseline"]["mean_tokens"],
        "harness_total_tokens": out["harness"]["total_tokens"],
        "baseline_total_tokens": out["baseline"]["total_tokens"],
        "harness_median_elapsed": out["harness"]["median_elapsed"],
        "baseline_median_elapsed": out["baseline"]["median_elapsed"],
        "harness_cache_read_ratio": out["harness"]["cache_read_ratio"],
        "baseline_cache_read_ratio": out["baseline"]["cache_read_ratio"],
        "harness_tokens_per_success": out["harness"]["tokens_per_success"],
        "baseline_tokens_per_success": out["baseline"]["tokens_per_success"],
        "harness_token_unknown_success": out["harness"]["token_unknown_success"],
        "baseline_token_unknown_success": out["baseline"]["token_unknown_success"],
        "harness_failure_taxonomy": out["harness"]["failure_taxonomy"],
        "baseline_failure_taxonomy": out["baseline"]["failure_taxonomy"],
        "modes": out,
    }


def default_results_dir():
    return Path(os.environ.get("BENCH_RESULTS_DIR", ROOT / "bench_results"))


def save_result(result, out_path=None):
    if out_path:
        p = Path(out_path)
    else:
        d = default_results_dir()
        d.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        p = d / f"{stamp}.json"
        i = 1
        while p.exists():
            p = d / f"{stamp}-{i}.json"
            i += 1
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(result, indent=2) + "\n")
    return p


def run_bench(tasks_dir, n_runs):
    tasks = sorted(p for p in tasks_dir.iterdir()
                   if p.is_dir() and (p / "task.json").exists())
    base = Path(tempfile.mkdtemp(prefix="bench-"))
    out_tasks = []
    for task_dir in tasks:
        name = task_dir.name
        h_runs, b_runs = [], []
        for i in range(n_runs):
            h_runs.append(run_harness(task_dir, base / f"h-{name}-{i}"))
            b_runs.append(run_baseline(task_dir, base / f"b-{name}-{i}"))
        out_tasks.append(aggregate_task(name, h_runs, b_runs))
    return {
        "schema": SCHEMA,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "runs_per_task": n_runs,
        "tasks_dir": str(tasks_dir),
        "tasks": out_tasks,
        "summary": aggregate_all(out_tasks),
    }


def compare_results(old, new):
    old_by = {t.get("name"): t for t in old.get("tasks", [])}
    new_by = {t.get("name"): t for t in new.get("tasks", [])}
    rows = []
    for name in sorted(set(old_by) | set(new_by)):
        o = old_by.get(name)
        n = new_by.get(name)
        if not o or not n:
            rows.append({"name": name, "only": "old" if o else "new"})
            continue
        row = {"name": name}
        for mode in ("harness", "baseline"):
            om, nm = o.get(mode) or {}, n.get(mode) or {}
            row[mode] = {
                k: {
                    "old": om.get(k), "new": nm.get(k),
                    "delta": (round(nm.get(k) - om.get(k), 4)
                              if isinstance(om.get(k), (int, float))
                              and isinstance(nm.get(k), (int, float)) else None),
                }
                for k in ("pass_at_1", "median_tokens", "mean_tokens",
                          "median_elapsed", "cache_read_ratio")
            }
        rows.append(row)
    summary = {}
    old_sum = old.get("summary") or {}
    new_sum = new.get("summary") or {}
    old_modes = old_sum.get("modes") or old_sum
    new_modes = new_sum.get("modes") or new_sum
    for mode in ("harness", "baseline"):
        os_ = old_modes.get(mode) or {}
        ns_ = new_modes.get(mode) or {}
        summary[mode] = {}
        for k in ("pass_at_1", "median_tokens", "mean_tokens",
                  "median_elapsed", "cache_read_ratio"):
            ov, nv = os_.get(k), ns_.get(k)
            summary[mode][k] = {
                "old": ov, "new": nv,
                "delta": (round(nv - ov, 4)
                          if isinstance(ov, (int, float)) and isinstance(nv, (int, float))
                          else None),
            }
    return {"schema": SCHEMA, "compare": True, "tasks": rows, "summary": summary}


def print_result(out):
    print(f"{'task':<22} {'mode':<9} {'pass@1':>7} {'med_tok':>8} "
          f"{'mean_tok':>9} {'cache_r':>8} {'med_s':>7}  failures")
    for t in out["tasks"]:
        for mode in ("harness", "baseline"):
            m = t[mode]
            fails = {k: v for k, v in m["failure_taxonomy"].items() if v}
            extra = "" if mode == "harness" else (
                f"  (dPass={t['delta']['pass_at_1']:+.2f} "
                f"dTok={t['delta']['median_tokens']:+.0f})")
            print(f"{t['name']:<22} {mode:<9} {m['pass_at_1']:>7.2f} "
                  f"{m['median_tokens']:>8.0f} {m['mean_tokens']:>9.0f} "
                  f"{m['cache_read_ratio']:>8.2f} {m['median_elapsed']:>7.2f}  "
                  f"{fails or '-'}{extra}")
    s = out["summary"]
    print()
    print("SUMMARY")
    print(f"  tasks: {s['tasks']}  runs/task: {out.get('runs_per_task')}")
    print(f"  harness pass@1: {s['harness_pass_at_1']}  "
          f"baseline pass@1: {s['baseline_pass_at_1']}")
    print(f"  harness median tokens: {s['harness_median_tokens']}  "
          f"baseline median tokens: {s['baseline_median_tokens']}")
    print(f"  harness mean tokens: {s['harness_mean_tokens']}  "
          f"baseline mean tokens: {s['baseline_mean_tokens']}")
    print(f"  harness median elapsed: {s['harness_median_elapsed']}s  "
          f"baseline median elapsed: {s['baseline_median_elapsed']}s")
    print(f"  harness cache_read ratio: {s['harness_cache_read_ratio']}  "
          f"baseline cache_read ratio: {s['baseline_cache_read_ratio']}")
    print(f"  harness token_unknown sukses (tanpa event token): "
          f"{s['harness_token_unknown_success']}  "
          f"baseline: {s['baseline_token_unknown_success']}")
    print(f"  harness failures: "
          f"{ {k: v for k, v in s['harness_failure_taxonomy'].items() if v} or '-' }")


def print_compare(cmp):
    print(f"{'task':<22} {'mode':<9} {'metric':<18} {'old':>10} {'new':>10} {'delta':>10}")
    for row in cmp["tasks"]:
        if "only" in row:
            print(f"{row['name']:<22} (only in {row['only']})")
            continue
        for mode in ("harness", "baseline"):
            for metric in ("pass_at_1", "median_tokens", "median_elapsed",
                           "cache_read_ratio"):
                cell = row[mode][metric]
                print(f"{row['name']:<22} {mode:<9} {metric:<18} "
                      f"{str(cell['old']):>10} {str(cell['new']):>10} "
                      f"{str(cell['delta']):>10}")
    print()
    print("SUMMARY")
    for mode in ("harness", "baseline"):
        for metric, cell in cmp["summary"][mode].items():
            print(f"  {mode:<9} {metric:<18} old={cell['old']} "
                  f"new={cell['new']} delta={cell['delta']}")


def load_result(path):
    return json.loads(Path(path).read_text())


def main(argv=None):
    ap = argparse.ArgumentParser(description="benchmark harness vs baseline opencode")
    ap.add_argument("tasks_dir", nargs="?", default=str(ROOT / "tasks"))
    ap.add_argument("--runs", type=int, default=1,
                    help="runs per task for harness and baseline (default 1)")
    ap.add_argument("--json", action="store_true", help="emit JSON")
    ap.add_argument("--out", default=None,
                    help="path to save result JSON (default bench_results/<ts>.json)")
    ap.add_argument("--compare", nargs="+", metavar="JSON", default=None,
                    help="compare two saved result files, or run then compare with one")
    args = ap.parse_args(argv)
    if args.runs < 1:
        ap.error("--runs must be >= 1")
    if args.compare and len(args.compare) not in (1, 2):
        ap.error("--compare takes one or two result JSON files")

    if args.compare and len(args.compare) == 2:
        cmp = compare_results(load_result(args.compare[0]),
                              load_result(args.compare[1]))
        if args.json:
            print(json.dumps(cmp, indent=2))
        else:
            print_compare(cmp)
        return 0

    tasks_dir = Path(args.tasks_dir)
    if not tasks_dir.is_dir():
        print(f"bench.py: not a directory: {tasks_dir}", file=sys.stderr)
        return 2
    out = run_bench(tasks_dir, args.runs)
    saved = save_result(out, args.out)
    out["saved"] = str(saved)
    if args.compare:
        cmp = compare_results(load_result(args.compare[0]), out)
        cmp["saved"] = str(saved)
        if args.json:
            print(json.dumps(cmp, indent=2))
        else:
            print_result(out)
            print()
            print(f"COMPARED against {args.compare[0]}")
            print_compare(cmp)
        return 0
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        print_result(out)
        print(f"\nsaved: {saved}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
