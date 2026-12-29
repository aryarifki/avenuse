#!/usr/bin/env python3
"""Learning loop from failed harness runs: classify -> one change -> trial -> adopt/discard.

Usage:
  python3 learn.py report [TASK ...] [--tasks-dir DIR] [--ledger FILE] [--json]
  python3 learn.py experiment TASK [--tasks-dir DIR] [--ledger FILE]
                              [--trials-dir DIR] [--json]

`report` scans task dirs for non-success runs (state.json/events.jsonl),
classifies the failure, and shows one proposed change per failure class.
`experiment` copies the failed task fresh (no state/events), applies exactly
one parameter change to the copy, runs run.py, and appends a lesson record to
lessons.jsonl: trial success -> change adopted into the original task
(including the successful run state/work); trial failure -> rejected, original
untouched.  Failures without a safe parameter change (contract/policy/stall)
are reported as manual decisions, never auto-changed.

Ceiling: only task runs (`tasks/`), not evolve.py archive; one change per
experiment; fresh rerun costs one full task run in tokens.
"""
import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import report

ROOT = Path(__file__).resolve().parent
RUN = ROOT / "run.py"
DEFAULT_TASKS_DIR = ROOT / "tasks"
DEFAULT_LEDGER = ROOT / "lessons.jsonl"
DEFAULT_TRIALS_DIR = ROOT / "learn_trials"
# Run artifacts ignored when making a fresh trial copy of a failed task.
RUN_ARTIFACTS = {
    "state.json", "events.jsonl", "effects.json", "effects.lock",
    "policy_violations.jsonl", "logs", "effect_logs",
}
# Files/dirs mirrored back to the original task when a trial is adopted.
ADOPT_ITEMS = (
    "task.json", "state.json", "events.jsonl", "effects.json",
    "policy_violations.jsonl", "work", "logs", "effect_logs",
)
NO_PROPOSAL = {
    "contract_violation": "inspect contract violation (agent tampered files); human decision on prompt/agent/contract",
    "policy_violation": "inspect blocked tool in events; human decision on policy/agent",
    "stall_limit_reached": "check hash unchanged across attempts; inspect check_tail/objective (manual)",
}


def load_json(path, default):
    return report.load_json(path, default)


def load_events(path):
    return report.load_events(path)


def set_path(obj, path, value):
    parts = path.split(".")
    cur = obj
    for part in parts[:-1]:
        if not isinstance(cur.get(part), dict):
            cur[part] = {}
        cur = cur[part]
    old = cur.get(parts[-1])
    cur[parts[-1]] = value
    return old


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
    raise SystemExit(f"learn.py: unknown task: {spec}")


def failure_signature(state):
    status = state.get("status", "missing")
    reason = state.get("stop_reason")
    if status in ("success", "missing", "running"):
        return None
    if status in ("contract_violation", "policy_violation"):
        return status
    if reason in ("attempts_exhausted", "token_budget_exceeded",
                  "turn_token_budget_exceeded", "time_budget_exceeded",
                  "stall_limit_reached"):
        return reason
    return reason or status or "unknown"


def observed_turn_tokens(events):
    vals = []
    for ev in events:
        if ev.get("type") != "turn":
            continue
        if ev.get("turn_tokens_used") is not None:
            vals.append(int(ev["turn_tokens_used"] or 0))
        else:
            tok = ev.get("tokens") or {}
            vals.append(sum(int(tok.get(k, 0) or 0) for k in report.TOKEN_KEYS))
    return max(vals) if vals else 0


def any_timeout(events):
    return any(ev.get("type") == "turn" and ev.get("timed_out") for ev in events)


def _int_budget(budget, key, default):
    try:
        return int(budget.get(key, default))
    except (TypeError, ValueError):
        return default


def propose(task, state, events, signature):
    """Return one deterministic change dict, or None if human decision needed."""
    budget = task.get("budget") if isinstance(task.get("budget"), dict) else {}
    if signature == "attempts_exhausted":
        old = _int_budget(budget, "attempts", 8)
        return {"path": "budget.attempts", "old": old,
                "new": max(old + 1, 1),
                "reason": f"attempts exhausted after {state.get('attempt', 0)}"}
    if signature == "token_budget_exceeded":
        old = _int_budget(budget, "tokens", 50000)
        return {"path": "budget.tokens", "old": old,
                "new": max(old * 2, old + 1000),
                "reason": "total token budget exhausted"}
    if signature == "turn_token_budget_exceeded":
        old = _int_budget(budget, "turn_tokens", 0)
        used = observed_turn_tokens(events)
        new = max(old * 2, used * 2, old + 1)
        return {"path": "budget.turn_tokens", "old": old, "new": new,
                "reason": f"single turn used {used} tokens over limit {old}"}
    if signature == "time_budget_exceeded":
        if any_timeout(events):
            old = _int_budget(budget, "minutes", 30)
            path = "budget.minutes"
            reason = "turn timeout observed before total deadline"
        else:
            old = _int_budget(budget, "total_minutes",
                              _int_budget(budget, "minutes", 30))
            path = "budget.total_minutes"
            reason = "total deadline exceeded"
        return {"path": path, "old": old,
                "new": max(old * 2, old + 1), "reason": reason}
    return None


def classify(task_dir):
    task_dir = Path(task_dir)
    task = load_json(task_dir / "task.json", {})
    state = load_json(task_dir / "state.json", {})
    events = load_events(task_dir / "events.jsonl")
    sig = failure_signature(state)
    if sig is None:
        return None
    proposal = propose(task, state, events, sig)
    rec = {
        "task": task.get("id", task_dir.name),
        "dir": str(task_dir),
        "status": state.get("status"),
        "stop_reason": state.get("stop_reason"),
        "attempts": state.get("attempt", 0),
        "total_tokens": sum(int((state.get("tokens") or {}).get(k, 0) or 0)
                            for k in report.TOKEN_KEYS),
        "signature": sig,
        "check_tail": (state.get("check_tail") or "")[-300:],
        "proposal": proposal,
        "manual_reason": None if proposal else NO_PROPOSAL.get(
            sig, "no safe automatic parameter change; inspect events/state"),
    }
    return rec


def load_ledger(path):
    p = Path(path)
    if not p.exists():
        return []
    out = []
    try:
        lines = p.read_text().splitlines()
    except OSError:
        return []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def append_ledger(path, rec):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def cmd_report(args):
    tasks_dir = Path(args.tasks_dir).resolve()
    dirs = [resolve(t, tasks_dir) for t in args.tasks] if args.tasks else discover(tasks_dir)
    runs = [f for f in (classify(d) for d in dirs) if f]
    ledger = load_ledger(args.ledger)
    by_sig = {}
    for f in runs:
        entry = by_sig.setdefault(f["signature"], {
            "count": 0, "tasks": [], "proposal": f["proposal"],
            "manual_reason": f["manual_reason"],
            "adopted": 0, "rejected": 0,
        })
        entry["count"] += 1
        entry["tasks"].append(f["task"])
        if entry["proposal"] is None and f["proposal"] is not None:
            entry["proposal"] = f["proposal"]
    for rec in ledger:
        if rec.get("type") != "lesson":
            continue
        entry = by_sig.setdefault(rec.get("signature") or "unknown", {
            "count": 0, "tasks": [], "proposal": rec.get("proposal"),
            "manual_reason": None, "adopted": 0, "rejected": 0,
        })
        if rec.get("outcome") == "adopted":
            entry["adopted"] += 1
        elif rec.get("outcome") == "rejected":
            entry["rejected"] += 1
    data = {
        "tasks_scanned": len(dirs),
        "failures": len(runs),
        "runs": runs,
        "by_signature": by_sig,
        "lessons_total": sum(1 for r in ledger if r.get("type") == "lesson"),
    }
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0
    print(f"tasks_scanned: {data['tasks_scanned']}  failures: {data['failures']}  "
          f"lessons_total: {data['lessons_total']}")
    if not runs:
        print("(no failed runs)")
    for sig, entry in sorted(by_sig.items()):
        print(f"\n[{sig}] count={entry['count']} tasks={','.join(entry['tasks'])} "
              f"adopted={entry['adopted']} rejected={entry['rejected']}")
        if entry["proposal"]:
            p = entry["proposal"]
            print(f"  propose: {p['path']} {p['old']} -> {p['new']} ({p['reason']})")
        else:
            print(f"  manual: {entry['manual_reason']}")
    return 0


def fresh_trial_copy(src, dst):
    def ignore(dirpath, names):
        return [n for n in names if n in RUN_ARTIFACTS]
    shutil.copytree(src, dst, ignore=ignore)


def unique_trial_dir(base, name):
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    stem = f"{name}-{int(time.time())}"
    cand = base / stem
    n = 1
    while cand.exists():
        n += 1
        cand = base / f"{stem}-{n}"
    return cand


def snapshot_original(original, trial):
    """Save failed-run evidence before an adopted trial replaces it."""
    keep = trial / "original_failed"
    keep.mkdir(parents=True, exist_ok=True)
    for name in ("task.json", "state.json", "events.jsonl", "effects.json"):
        p = Path(original) / name
        if p.exists():
            shutil.copy2(p, keep / name)
    if (Path(original) / "logs").is_dir():
        shutil.copytree(Path(original) / "logs", keep / "logs", dirs_exist_ok=True)
    return keep


def mirror_trial_to_original(trial, original):
    original = Path(original)
    managed = ("state.json", "events.jsonl", "effects.json", "effects.lock",
               "policy_violations.jsonl", "logs", "effect_logs", "work")
    for name in managed:
        p = original / name
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        elif p.exists() or p.is_symlink():
            p.unlink()
    for name in ADOPT_ITEMS:
        src = Path(trial) / name
        dst = original / name
        if src.is_dir():
            shutil.copytree(src, dst)
        elif src.exists():
            shutil.copy2(src, dst)


def cmd_experiment(args):
    tasks_dir = Path(args.tasks_dir).resolve()
    original = resolve(args.task, tasks_dir)
    rec = classify(original)
    if rec is None:
        out = {"task": original.name, "outcome": "skipped",
               "reason": "not a failed run (success/missing/running)"}
        print(json.dumps(out, indent=2) if args.json else f"skipped: {out['reason']}")
        return 2
    if rec["proposal"] is None:
        out = {"task": original.name, "outcome": "manual",
               "signature": rec["signature"], "reason": rec["manual_reason"]}
        print(json.dumps(out, indent=2) if args.json else
              f"manual: {out['signature']}: {out['reason']}")
        return 2

    trial = unique_trial_dir(args.trials_dir, original.name)
    fresh_trial_copy(original, trial)
    task = load_json(trial / "task.json", {})
    old = set_path(task, rec["proposal"]["path"], rec["proposal"]["new"])
    (trial / "task.json").write_text(json.dumps(task, indent=2) + "\n")
    t0 = time.time()
    p = subprocess.run([sys.executable, str(RUN), str(trial)],
                       capture_output=True, text=True)
    elapsed = round(time.time() - t0, 1)
    tstate = load_json(trial / "state.json", {})
    tr = report.summarize(trial)
    adopted = tstate.get("status") == "success"
    lesson = {
        "type": "lesson", "ts": int(time.time()),
        "task": rec["task"], "signature": rec["signature"],
        "failure": {"status": rec["status"], "stop_reason": rec["stop_reason"],
                    "attempts": rec["attempts"]},
        "proposal": {**rec["proposal"], "applied_old": old},
        "trial": {
            "dir": str(trial), "status": tstate.get("status"),
            "stop_reason": tstate.get("stop_reason"),
            "attempts": tr.get("attempts"), "total_tokens": tr.get("total_tokens"),
            "elapsed_secs": elapsed, "rc": p.returncode,
            "check_tail": (tstate.get("check_tail") or "")[-300:],
        },
        "outcome": "adopted" if adopted else "rejected",
    }
    if adopted:
        snapshot_original(original, trial)
        mirror_trial_to_original(trial, original)
    append_ledger(args.ledger, lesson)
    out = {"task": rec["task"], "signature": rec["signature"],
           "proposal": lesson["proposal"], "outcome": lesson["outcome"],
           "trial": lesson["trial"]}
    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
    else:
        pr = lesson["proposal"]
        tr = lesson["trial"]
        print(f"[{lesson['outcome']}] {rec['task']} ({rec['signature']}): "
              f"{pr['path']} {pr['old']} -> {pr['new']}; "
              f"trial status={tr['status']} attempts={tr['attempts']} "
              f"tokens={tr['total_tokens']} elapsed={elapsed}s")
    return 0 if adopted else 1


def main():
    ap = argparse.ArgumentParser(description="learning loop from failed harness runs")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--tasks-dir", default=str(DEFAULT_TASKS_DIR))
        p.add_argument("--ledger", default=str(DEFAULT_LEDGER))
        p.add_argument("--json", action="store_true")

    p = sub.add_parser("report", help="classify failed runs and show proposed change")
    p.add_argument("tasks", nargs="*")
    common(p)
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("experiment", help="trial one parameter change on a task copy")
    p.add_argument("task")
    p.add_argument("--trials-dir", default=str(DEFAULT_TRIALS_DIR))
    common(p)
    p.set_defaults(func=cmd_experiment)

    args = ap.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
