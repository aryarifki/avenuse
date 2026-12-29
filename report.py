#!/usr/bin/env python3
"""Summarize a harness task from durable state, events, and effect ledger.

Usage:
  python3 report.py <task_dir>
  python3 report.py --json <task_dir>
"""
import argparse
import json
import sys
import time
from pathlib import Path

TOKEN_KEYS = ("input", "output", "reasoning", "cache_read", "cache_write")
PENDING = ("submitted", "outcome_unknown")


def load_json(path, default):
    p = Path(path)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return default


def load_events(path):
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
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict):
            out.append(ev)
    return out


def summarize(task_dir):
    task_dir = Path(task_dir)
    task = load_json(task_dir / "task.json", {})
    state = load_json(task_dir / "state.json", {})
    events = load_events(task_dir / "events.jsonl")
    ledger = load_json(task_dir / "effects.json", {"operations": {}})
    operations = ledger.get("operations") if isinstance(ledger, dict) else {}
    if not isinstance(operations, dict):
        operations = {}

    tokens = state.get("tokens") or {}
    tok = {k: int(tokens.get(k, 0) or 0) for k in TOKEN_KEYS}
    total_tokens = sum(tok.values())

    started = state.get("started_at")
    elapsed = None
    if started:
        end = events[-1].get("ts") if events else None
        if end is None or state.get("status") == "running":
            end = int(time.time())
        try:
            elapsed = max(0.0, round(float(end) - float(started), 1))
        except (TypeError, ValueError):
            elapsed = None

    turns = []
    recoveries = []
    stops = []
    for ev in events:
        etype = ev.get("type")
        if etype == "turn":
            t = ev.get("tokens") or {}
            turns.append({
                "attempt": ev.get("attempt"),
                "rc": ev.get("rc"),
                "outcome": ev.get("outcome"),
                "exit": ev.get("exit"),
                "secs": ev.get("secs"),
                "timed_out": bool(ev.get("timed_out")),
                "session": ev.get("session"),
                "unknown_reason": ev.get("unknown_reason"),
                "tokens_total": sum(int(t.get(k, 0) or 0) for k in TOKEN_KEYS),
                "log": ev.get("log"),
            })
        elif etype in ("recovery", "recovery_needed"):
            recoveries.append({
                "type": etype,
                "attempt": ev.get("attempt"),
                "outcome": ev.get("outcome"),
                "reason": ev.get("reason"),
                "exit": ev.get("exit"),
                "effects": ev.get("effects"),
                "pending_effects": ev.get("pending_effects"),
            })
        elif etype == "stop":
            stops.append({
                "status": ev.get("status"),
                "reason": ev.get("reason"),
                "attempt": ev.get("attempt"),
                "elapsed_secs": ev.get("elapsed_secs"),
            })

    effects = []
    for key, entry in sorted(operations.items()):
        if not isinstance(entry, dict):
            continue
        effects.append({
            "key": key,
            "status": entry.get("status"),
            "attempts": entry.get("attempts", 0),
            "exit": entry.get("exit"),
            "confirmed_by": entry.get("confirmed_by"),
            "updated_at": entry.get("updated_at"),
            "log": entry.get("log"),
        })
    pending = [e["key"] for e in effects if e["status"] in PENDING]

    return {
        "id": task.get("id", task_dir.name),
        "status": state.get("status", "missing"),
        "stop_reason": state.get("stop_reason"),
        "attempts": state.get("attempt", 0),
        "started_at": started,
        "deadline_at": state.get("deadline_at"),
        "elapsed_secs": elapsed,
        "tokens": tok,
        "total_tokens": total_tokens,
        "cost": round(float(tokens.get("cost", 0.0) or 0.0), 6),
        "turns": turns,
        "timeouts": sum(1 for t in turns if t["timed_out"]),
        "recoveries": recoveries,
        "stops": stops,
        "effects": effects,
        "pending_effects": pending,
    }


def format_text(s):
    lines = [
        f"task: {s['id']}",
        f"status: {s['status']}" + (f" (stop_reason={s['stop_reason']})" if s["stop_reason"] else ""),
        f"attempts: {s['attempts']}  elapsed_secs: {s['elapsed_secs']}  deadline_at: {s['deadline_at']}",
        f"total_tokens: {s['total_tokens']}  cost: {s['cost']}",
        "tokens: " + " ".join(f"{k}={s['tokens'][k]}" for k in TOKEN_KEYS),
        f"timeouts: {s['timeouts']}",
    ]
    if s["turns"]:
        lines.append("turns:")
        for t in s["turns"]:
            extra = f" ({t['unknown_reason']})" if t["unknown_reason"] else ""
            lines.append(
                f"  #{t['attempt']} rc={t['rc']} outcome={t['outcome']} "
                f"exit={t['exit']} secs={t['secs']} timed_out={t['timed_out']} "
                f"tokens={t['tokens_total']}{extra}"
            )
    if s["recoveries"]:
        lines.append("recoveries:")
        for r in s["recoveries"]:
            label = r["type"]
            if r["type"] == "recovery":
                label += f" outcome={r['outcome']}"
            else:
                label += f" reason={r['reason']}"
            lines.append(
                f"  {label} attempt={r['attempt']} exit={r['exit']} "
                f"pending={len(r['pending_effects'] or [])}"
            )
    if s["effects"]:
        lines.append("effects:")
        for e in s["effects"]:
            lines.append(
                f"  {e['key']} status={e['status']} attempts={e['attempts']} "
                f"exit={e['exit']} confirmed_by={e['confirmed_by']}"
            )
    lines.append("pending effects: " + (", ".join(s["pending_effects"]) if s["pending_effects"] else "(none)"))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="summarize harness task")
    ap.add_argument("task_dir")
    ap.add_argument("--json", action="store_true", help="emit JSON")
    args = ap.parse_args()
    task_dir = Path(args.task_dir)
    if not task_dir.is_dir():
        print(f"report.py: not a directory: {task_dir}", file=sys.stderr)
        sys.exit(2)
    summary = summarize(task_dir)
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(format_text(summary))


if __name__ == "__main__":
    main()
