#!/usr/bin/env python3
"""Idempotent wrapper + reconciliation ledger for actions with external effects.

Usage:
  python3 /root/harness/effect.py --key KEY [--reconcile CMD] [--timeout SEC] -- CMD [ARGS...]
  python3 /root/harness/effect.py --key KEY --status
  python3 /root/harness/effect.py --list

Task directory is resolved from --task-dir, HARNESS_TASK_DIR, or cwd=<task>/work.
The ledger is <task>/effects.json; full command output is written to <task>/effect_logs/.

Reconcile command exit-code contract:
  0  effect is already present / applied  -> confirm without re-executing
  3  effect is definitely absent          -> operation may be retried
  *  cannot determine                     -> stay outcome_unknown, do NOT retry
"""
import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

DEFAULT_RECONCILE_TIMEOUT = 60
MAX_TAIL = 1200
UNRESOLVED = ("submitted", "outcome_unknown")


def now():
    return int(time.time())


def tail(s, n=MAX_TAIL):
    s = (s or "").strip()
    return s[-n:]


def task_dir_from(explicit=None):
    if explicit:
        return Path(explicit).resolve()
    env = os.environ.get("HARNESS_TASK_DIR")
    if env:
        return Path(env).resolve()
    cwd = Path.cwd().resolve()
    if cwd.name == "work" and (cwd.parent / "task.json").exists():
        return cwd.parent
    raise SystemExit("effect.py: set --task-dir/HARNESS_TASK_DIR or run inside <task>/work")


def ledger_path(task_dir):
    return Path(task_dir) / "effects.json"


def work_dir(task_dir):
    w = Path(task_dir) / "work"
    return w if w.is_dir() else Path(task_dir)


def empty_ledger():
    return {"version": 1, "operations": {}}


def load_ledger(task_dir):
    p = ledger_path(task_dir)
    if not p.exists():
        return empty_ledger()
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError) as e:
        raise RuntimeError(f"cannot read ledger {p}: {e}")
    if not isinstance(data, dict) or not isinstance(data.get("operations"), dict):
        raise RuntimeError(f"invalid ledger shape: {p}")
    return data


def save_ledger(task_dir, ledger):
    p = ledger_path(task_dir)
    tmp = p.with_suffix(".json.tmp")
    with open(tmp, "w") as f:
        json.dump(ledger, f, indent=2, ensure_ascii=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)


@contextmanager
def ledger_lock(task_dir):
    p = Path(task_dir) / "effects.lock"
    with open(p, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def command_fp(command, reconcile):
    payload = json.dumps(
        {"command": list(command), "reconcile": reconcile},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def safe_key(key):
    return "".join(c if (c.isalnum() or c in "._-") else "_" for c in key)[:80] or "key"


def emit(obj, code):
    print(json.dumps(obj, ensure_ascii=False))
    sys.exit(code)


def subprocess_env(task_dir, key):
    env = os.environ.copy()
    env["HARNESS_TASK_DIR"] = str(task_dir)
    env["HARNESS_EFFECT_KEY"] = key
    env["IDEMPOTENCY_KEY"] = key
    return env


def as_text(x):
    if x is None:
        return ""
    if isinstance(x, bytes):
        return x.decode(errors="replace")
    return x


def run_reconcile(entry, task_dir, key):
    cmd = entry.get("reconcile")
    if not cmd:
        return None
    timeout = entry.get("reconcile_timeout") or DEFAULT_RECONCILE_TIMEOUT
    try:
        p = subprocess.run(
            cmd,
            shell=True,
            cwd=work_dir(task_dir),
            env=subprocess_env(task_dir, key),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {"exit": p.returncode, "tail": tail(p.stdout + p.stderr, 500), "at": now()}
    except subprocess.TimeoutExpired:
        return {"exit": 124, "tail": "reconcile timeout", "at": now()}
    except OSError as e:
        return {"exit": 127, "tail": f"reconcile spawn error: {e}", "at": now()}


def apply_reconcile(entry, result):
    entry["last_reconcile"] = {
        "exit": result["exit"],
        "tail": result.get("tail", ""),
        "at": result.get("at", now()),
    }
    if result["exit"] == 0:
        entry["status"] = "confirmed"
        entry["confirmed_by"] = "reconcile"
        entry["confirmed_at"] = now()
        entry.pop("unknown_reason", None)
        return "applied"
    if result["exit"] == 3:
        entry["status"] = "failed"
        entry["failed_reason"] = "reconciled_absent"
        entry.pop("unknown_reason", None)
        return "absent"
    entry["status"] = "outcome_unknown"
    entry["unknown_reason"] = "reconcile_inconclusive"
    return "unknown"


def write_log(task_dir, key, attempt, output):
    logs = Path(task_dir) / "effect_logs"
    logs.mkdir(exist_ok=True)
    name = f"{safe_key(key)}-{attempt}.log"
    (logs / name).write_text(output or "")
    return f"effect_logs/{name}"


def unresolved_keys(task_dir):
    try:
        with ledger_lock(task_dir):
            ledger = load_ledger(task_dir)
    except RuntimeError:
        return []
    return [
        k for k, e in ledger["operations"].items()
        if e.get("status") in UNRESOLVED
    ]


def reconcile_pending(task_dir):
    """Run each unresolved operation's reconcile command. Returns a summary list."""
    results = []
    task_dir = Path(task_dir).resolve()
    with ledger_lock(task_dir):
        ledger = load_ledger(task_dir)
        changed = False
        for key, entry in ledger["operations"].items():
            if entry.get("status") not in UNRESOLVED:
                continue
            rec = run_reconcile(entry, task_dir, key)
            if rec is None:
                results.append({
                    "key": key,
                    "result": "no_reconcile",
                    "status": entry.get("status", "outcome_unknown"),
                })
                continue
            outcome = apply_reconcile(entry, rec)
            changed = True
            results.append({
                "key": key,
                "result": outcome,
                "status": entry["status"],
                "reconcile_exit": rec["exit"],
            })
        if changed:
            save_ledger(task_dir, ledger)
    return results


def main():
    ap = argparse.ArgumentParser(description="idempotent effect wrapper")
    ap.add_argument("--key", required=True, help="stable idempotency key for this operation")
    ap.add_argument("--reconcile", default=None,
                    help="shell command: exit 0=applied, 3=absent, other=unknown")
    ap.add_argument("--timeout", type=float, default=None,
                    help="command timeout in seconds (timeout -> outcome_unknown)")
    ap.add_argument("--reconcile-timeout", type=float, default=DEFAULT_RECONCILE_TIMEOUT)
    ap.add_argument("--task-dir", default=None)
    ap.add_argument("--status", action="store_true", help="print one operation and exit")
    ap.add_argument("--list", action="store_true", help="print all operations and exit")
    ap.add_argument("command", nargs=argparse.REMAINDER)
    args = ap.parse_args()

    key = args.key.strip()
    if not key or len(key) > 200:
        emit({"error": "invalid key (must be 1..200 chars)"}, 2)
    task_dir = task_dir_from(args.task_dir)

    if args.list:
        with ledger_lock(task_dir):
            ledger = load_ledger(task_dir)
        emit(ledger, 0)

    if args.status:
        with ledger_lock(task_dir):
            ledger = load_ledger(task_dir)
        entry = ledger["operations"].get(key)
        if entry is None:
            emit({"key": key, "status": "missing"}, 1)
        emit(entry, 0)

    command = args.command
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        emit({"error": "no command; use: effect.py --key KEY -- CMD [ARGS...]"}, 2)

    fp = command_fp(command, args.reconcile)

    # Hold the lock across execution so concurrent callers cannot race a
    # submitted-but-not-yet-confirmed operation into a duplicate side effect.
    with ledger_lock(task_dir):
        ledger = load_ledger(task_dir)
        ops = ledger["operations"]
        entry = ops.get(key)

        if entry is not None and entry.get("command_fp") != fp:
            emit({
                "key": key,
                "status": entry.get("status"),
                "error": "idempotency key conflict: command/reconcile differs",
            }, 2)

        if entry is not None:
            status = entry.get("status")
            if status == "confirmed":
                emit({
                    "key": key,
                    "status": "confirmed",
                    "replayed": True,
                    "resolved_by_reconcile": False,
                    "output_tail": entry.get("output_tail", ""),
                    "log": entry.get("log"),
                }, 0)

            if status in UNRESOLVED:
                rec = run_reconcile(entry, task_dir, key)
                if rec is None:
                    save_ledger(task_dir, ledger)
                    emit({
                        "key": key,
                        "status": "outcome_unknown",
                        "replayed": False,
                        "error": "prior outcome unknown and no reconcile command; refusing retry",
                        "log": entry.get("log"),
                    }, 4)
                outcome = apply_reconcile(entry, rec)
                if outcome == "applied":
                    save_ledger(task_dir, ledger)
                    emit({
                        "key": key,
                        "status": "confirmed",
                        "replayed": True,
                        "resolved_by_reconcile": True,
                        "reconcile_exit": rec["exit"],
                        "output_tail": entry.get("output_tail", ""),
                        "log": entry.get("log"),
                    }, 0)
                if outcome == "unknown":
                    save_ledger(task_dir, ledger)
                    emit({
                        "key": key,
                        "status": "outcome_unknown",
                        "replayed": False,
                        "resolved_by_reconcile": False,
                        "reconcile_exit": rec["exit"],
                        "error": "reconcile inconclusive; refusing retry",
                    }, 4)
                # outcome == "absent": definitely not applied -> retry below.
        else:
            entry = {
                "key": key,
                "command_fp": fp,
                "command": list(command),
                "reconcile": args.reconcile,
                "reconcile_timeout": args.reconcile_timeout,
                "created_at": now(),
                "attempts": 0,
            }
            ops[key] = entry

        entry["command"] = list(command)
        entry["reconcile"] = args.reconcile
        entry["reconcile_timeout"] = args.reconcile_timeout
        entry["status"] = "submitted"
        entry["attempts"] = int(entry.get("attempts", 0)) + 1
        entry["updated_at"] = now()
        entry.pop("unknown_reason", None)
        entry.pop("failed_reason", None)
        save_ledger(task_dir, ledger)  # durable BEFORE the side effect

        timeout = args.timeout if args.timeout and args.timeout > 0 else None
        try:
            p = subprocess.run(
                command,
                cwd=work_dir(task_dir),
                env=subprocess_env(task_dir, key),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            rc, out, err = p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired as e:
            rc = 124
            out = as_text(e.stdout)
            err = as_text(e.stderr) + "\ncommand timeout"
        except FileNotFoundError as e:
            entry["status"] = "failed"
            entry["exit"] = 127
            entry["failed_reason"] = str(e)
            entry["updated_at"] = now()
            save_ledger(task_dir, ledger)
            emit({"key": key, "status": "failed", "exit": 127, "error": str(e)}, 127)
        except OSError as e:
            entry["status"] = "failed"
            entry["exit"] = 127
            entry["failed_reason"] = str(e)
            entry["updated_at"] = now()
            save_ledger(task_dir, ledger)
            emit({"key": key, "status": "failed", "exit": 127, "error": str(e)}, 127)

        full = out + ("\n" + err if err else "")
        entry["exit"] = rc
        entry["output_tail"] = tail(full)
        entry["log"] = write_log(task_dir, key, entry["attempts"], full)
        entry["updated_at"] = now()

        if rc == 0:
            entry["status"] = "confirmed"
            entry["confirmed_by"] = "command_exit_0"
            entry["confirmed_at"] = now()
            save_ledger(task_dir, ledger)
            emit({
                "key": key,
                "status": "confirmed",
                "replayed": False,
                "resolved_by_reconcile": False,
                "exit": 0,
                "output_tail": entry["output_tail"],
                "log": entry["log"],
            }, 0)

        # Non-zero / timeout: the effect may have happened. Reconcile or stay unknown.
        rec = run_reconcile(entry, task_dir, key)
        if rec is not None:
            outcome = apply_reconcile(entry, rec)
            if outcome == "applied":
                save_ledger(task_dir, ledger)
                emit({
                    "key": key,
                    "status": "confirmed",
                    "replayed": False,
                    "resolved_by_reconcile": True,
                    "exit": rc,
                    "reconcile_exit": rec["exit"],
                    "output_tail": entry["output_tail"],
                    "log": entry["log"],
                }, 0)
            if outcome == "absent":
                save_ledger(task_dir, ledger)
                emit({
                    "key": key,
                    "status": "failed",
                    "replayed": False,
                    "exit": rc,
                    "output_tail": entry["output_tail"],
                    "log": entry["log"],
                }, rc if 0 < rc < 256 else 1)
        entry["status"] = "outcome_unknown"
        entry["unknown_reason"] = (
            "reconcile_inconclusive" if rec is not None else "nonzero_or_timeout_without_reconcile"
        )
        entry["updated_at"] = now()
        save_ledger(task_dir, ledger)
        emit({
            "key": key,
            "status": "outcome_unknown",
            "replayed": False,
            "exit": rc,
            "error": "effect may have been applied; reconcile before retry",
            "reconcile_exit": rec["exit"] if rec else None,
            "output_tail": entry["output_tail"],
            "log": entry["log"],
        }, 4)


if __name__ == "__main__":
    main()
