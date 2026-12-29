#!/usr/bin/env python3
"""Manage many harness tasks: list, run queue, aggregate status, reset.

Usage:
  python3 manage.py list   [--tasks-dir DIR] [--json]
  python3 manage.py status [TASK ...] [--tasks-dir DIR] [--json]
  python3 manage.py run    [TASK ...] [--parallel N] [--tasks-dir DIR] [--json]
  python3 manage.py reset  [TASK ...] [--all] [--logs] [--tasks-dir DIR] [--json]

Parallel graph (phase 4): each task is an independent unit -- own task dir,
own work/, own effect.py ledger. --parallel N runs up to N tasks at once;
safe as long as tasks only write inside their own directory. Ceiling: no
intra-task unit graph yet; add when one task needs independent subunits.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import report

RUN = str(Path(__file__).resolve().with_name("run.py"))
DEFAULT_TASKS_DIR = Path(__file__).resolve().parent / "tasks"
TOKEN_KEYS = report.TOKEN_KEYS
RESET_FILES = ("state.json", "events.jsonl", "effects.json", "effects.lock",
               "policy_violations.jsonl")


def discover(tasks_dir):
    tasks_dir = Path(tasks_dir)
    if not tasks_dir.is_dir():
        return []
    return sorted((p for p in tasks_dir.iterdir()
                   if p.is_dir() and (p / "task.json").exists()),
                  key=lambda p: p.name)


def resolve(spec, tasks_dir):
    p = Path(spec)
    if p.is_dir() and (p / "task.json").exists():
        return p.resolve()
    p = Path(tasks_dir) / spec
    if p.is_dir() and (p / "task.json").exists():
        return p.resolve()
    raise SystemExit(f"manage.py: unknown task: {spec}")


def select_tasks(specs, tasks_dir):
    if specs:
        return [resolve(s, tasks_dir) for s in specs]
    return discover(tasks_dir)


def summarize(task_dir):
    name = Path(task_dir).name
    s = report.summarize(task_dir)
    return {"name": name, **s}


def aggregate(items):
    by_status = {}
    by_stop = {}
    tokens = {k: 0 for k in TOKEN_KEYS}
    total_tokens = 0
    attempts = 0
    timeouts = 0
    cost = 0.0
    elapsed = 0.0
    pending = 0
    for s in items:
        status = s.get("status") or "missing"
        by_status[status] = by_status.get(status, 0) + 1
        reason = s.get("stop_reason")
        if reason:
            by_stop[reason] = by_stop.get(reason, 0) + 1
        for k in TOKEN_KEYS:
            tokens[k] += int((s.get("tokens") or {}).get(k, 0) or 0)
        total_tokens += int(s.get("total_tokens", 0) or 0)
        attempts += int(s.get("attempts", 0) or 0)
        timeouts += int(s.get("timeouts", 0) or 0)
        cost += float(s.get("cost", 0.0) or 0.0)
        if s.get("elapsed_secs") is not None:
            elapsed += float(s["elapsed_secs"])
        pending += len(s.get("pending_effects") or [])
    return {
        "tasks": len(items),
        "by_status": by_status,
        "by_stop_reason": by_stop,
        "attempts": attempts,
        "tokens": tokens,
        "total_tokens": total_tokens,
        "cost": round(cost, 6),
        "timeouts": timeouts,
        "pending_effects": pending,
        "elapsed_secs": round(elapsed, 1),
    }


def format_aggregate(agg):
    parts = [
        f"tasks: {agg['tasks']}",
        "by_status: " + (" ".join(f"{k}={v}" for k, v in sorted(agg["by_status"].items())) or "(none)"),
        f"attempts: {agg['attempts']}  total_tokens: {agg['total_tokens']}  cost: {agg['cost']}",
        "tokens: " + " ".join(f"{k}={agg['tokens'][k]}" for k in TOKEN_KEYS),
        f"timeouts: {agg['timeouts']}  pending_effects: {agg['pending_effects']}  elapsed_secs: {agg['elapsed_secs']}",
    ]
    if agg["by_stop_reason"]:
        parts.append("by_stop_reason: " + " ".join(
            f"{k}={v}" for k, v in sorted(agg["by_stop_reason"].items())))
    return "\n".join(parts)


def cmd_list(args):
    tasks_dir = Path(args.tasks_dir).resolve()
    items = [summarize(t) for t in discover(tasks_dir)]
    if args.json:
        print(json.dumps({"tasks": items, "aggregate": aggregate(items)}, indent=2))
        return 0
    if not items:
        print("(no tasks)")
        return 0
    print(f"{'name':<24} {'status':<18} {'attempts':>8} {'tokens':>10}  stop_reason")
    for s in items:
        print(f"{s['name']:<24} {str(s['status']):<18} {s['attempts']:>8} "
              f"{s['total_tokens']:>10}  {s.get('stop_reason') or ''}")
    return 0


def cmd_status(args):
    tasks_dir = Path(args.tasks_dir).resolve()
    dirs = select_tasks(args.tasks, tasks_dir)
    items = [summarize(t) for t in dirs]
    agg = aggregate(items)
    if args.json:
        print(json.dumps({"tasks": items, "aggregate": agg}, indent=2))
        return 0
    for i, s in enumerate(items):
        if i:
            print()
        print(report.format_text(s))
    if items:
        print()
    print("AGGREGATE")
    print(format_aggregate(agg))
    return 0


def run_one(task_dir):
    p = subprocess.run([sys.executable, RUN, str(task_dir)],
                       capture_output=True, text=True)
    return {
        "name": task_dir.name, "task": str(task_dir), "rc": p.returncode,
        "stdout_tail": (p.stdout or "")[-1000:],
        "stderr_tail": (p.stderr or "")[-500:],
    }


def cmd_run(args):
    tasks_dir = Path(args.tasks_dir).resolve()
    dirs = select_tasks(args.tasks, tasks_dir)
    if not args.tasks:
        pending = []
        for t in dirs:
            st = report.summarize(t).get("status")
            if st != "success":
                pending.append(t)
        dirs = pending

    def run_and_report(t):
        r = run_one(t)
        if not args.json:
            tail = r["stdout_tail"].strip().splitlines()
            line = f"[run] {r['name']}: rc={r['rc']}"
            if tail:
                line += f"\n  {tail[-1][:200]}"
            print(line)  # single print: safe from multiple threads
        return r

    parallel = max(1, args.parallel)
    if parallel > 1 and len(dirs) > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=parallel) as ex:
            results = list(ex.map(run_and_report, dirs))
    else:
        results = [run_and_report(t) for t in dirs]
    items = [summarize(t) for t in dirs]
    agg = aggregate(items)
    agg["run_failures"] = sum(1 for r in results if r["rc"] != 0)
    if args.json:
        print(json.dumps({"results": results, "tasks": items, "aggregate": agg}, indent=2))
    else:
        if items:
            print()
        print("AGGREGATE")
        print(format_aggregate(agg))
        if results:
            print(f"run_failures: {agg['run_failures']}")
    return 0 if all(r["rc"] == 0 for r in results) else 1


def reset_task(task_dir, include_logs=False):
    removed = []
    task_dir = Path(task_dir)
    for name in RESET_FILES:
        p = task_dir / name
        if p.exists() or p.is_symlink():
            p.unlink(missing_ok=True)
            removed.append(name)
    if include_logs:
        for name in ("logs", "effect_logs"):
            d = task_dir / name
            if d.is_dir():
                shutil.rmtree(d)
                removed.append(name + "/")
    return removed


def cmd_reset(args):
    tasks_dir = Path(args.tasks_dir).resolve()
    if args.all:
        if args.tasks:
            raise SystemExit("manage.py: use TASK ... or --all, not both")
        dirs = discover(tasks_dir)
    else:
        if not args.tasks:
            raise SystemExit("manage.py: reset needs TASK ... or --all")
        dirs = select_tasks(args.tasks, tasks_dir)
    out = []
    for t in dirs:
        out.append({"name": t.name, "removed": reset_task(t, args.logs)})
        if not args.json:
            print(f"[reset] {t.name}: {', '.join(out[-1]['removed']) or '(nothing)'}")
    if args.json:
        print(json.dumps({"reset": out}, indent=2))
    return 0


def main():
    ap = argparse.ArgumentParser(description="manage harness tasks")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--tasks-dir", default=str(DEFAULT_TASKS_DIR))
        p.add_argument("--json", action="store_true")

    p = sub.add_parser("list", help="list tasks and aggregate summary")
    common(p)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("status", help="per-task report + aggregate")
    p.add_argument("tasks", nargs="*")
    common(p)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("run", help="run queue sequentially (default: non-success)")
    p.add_argument("tasks", nargs="*")
    p.add_argument("--parallel", type=int, default=1,
                   help="max concurrent tasks (1 = sequential)")
    common(p)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("reset", help="reset task state (keeps work/)")
    p.add_argument("tasks", nargs="*")
    p.add_argument("--all", action="store_true", help="reset all discovered tasks")
    p.add_argument("--logs", action="store_true", help="also remove logs/ and effect_logs/")
    common(p)
    p.set_defaults(func=cmd_reset)

    args = ap.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
