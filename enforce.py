#!/usr/bin/env python3
"""Lightweight command policy guard for direct network/effect commands.

run.py prepends a per-turn directory of symlinks to this script to PATH.
Commands run through effect.py (HARNESS_EFFECT_KEY + effect.py ancestor) are
allowed. Direct invocations are blocked + logged in enforce/strict mode, or
logged and allowed in audit mode.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

DEFAULT_BLOCKED_TOOLS = (
    "apt", "apt-get", "apk", "aria2c", "axel", "curl", "dnf", "ftp", "gh",
    "git", "http", "https", "links", "lynx", "nc", "ncat", "netcat", "npm",
    "npx", "pip", "pip3", "pnpm", "rsync", "scp", "sftp", "socat", "ssh",
    "telnet", "wget", "yarn", "yum",
)
SHELL_TOOLS = ("bash", "dash", "sh")
GIT_NET_SUBCMDS = ("clone", "fetch", "ls-remote", "pull", "push")


def blocked_tools():
    raw = os.environ.get("HARNESS_POLICY_BLOCKED")
    if raw is None:
        return list(DEFAULT_BLOCKED_TOOLS)
    return [x.strip() for x in raw.split(",") if x.strip()]


def shell_command(args):
    for i, a in enumerate(args):
        if a == "-c":
            return args[i + 1] if i + 1 < len(args) else ""
        if a.startswith("-") and not a.startswith("--") and "c" in a[1:]:
            if i + 1 < len(args):
                return args[i + 1]
    return ""


def abs_tool_pattern(tool):
    return re.compile(
        r"(?:^|[;&|(`]\s*|\b(?:exec|env|nohup|sudo|time)\s+)"
        r"(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)*"
        r"/(?:[A-Za-z0-9_.+-]+/)*" + re.escape(tool) + r"(?![A-Za-z0-9_.-])"
    )


def needs_guard(tool, args, blocked):
    if tool in SHELL_TOOLS:
        cmd = shell_command(args)
        if not cmd:
            return None
        for t in blocked:
            if t in SHELL_TOOLS or t == "git":
                continue
            if abs_tool_pattern(t).search(cmd):
                return f"absolute path to blocked tool {t} in shell command"
        if "git" in blocked and abs_tool_pattern("git").search(cmd):
            if any(re.search(r"(?:^|\s)" + re.escape(s) + r"(?:\s|$)", cmd)
                   for s in GIT_NET_SUBCMDS):
                return "absolute path to blocked git network command in shell command"
        return None
    if tool == "git":
        if "git" not in blocked:
            return None
        if any(a in GIT_NET_SUBCMDS for a in args):
            return "direct git network command"
        return None
    if tool in blocked:
        return f"direct use of {tool}"
    return None


def called_by_effect():
    if not os.environ.get("HARNESS_EFFECT_KEY"):
        return False
    pid = os.getpid()
    for _ in range(32):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
            rest = stat[stat.rfind(")") + 2:].split()
            ppid = int(rest[1])
            if ppid <= 1:
                break
            raw = Path(f"/proc/{ppid}/cmdline").read_bytes().decode(errors="replace")
            parts = [p for p in raw.split("\0") if p]
            if any(Path(part).name == "effect.py" for part in parts):
                return True
            pid = ppid
        except (OSError, ValueError, IndexError):
            break
    return False


def log_violation(tool, args, reason, mode, blocked):
    path = os.environ.get("HARNESS_POLICY_LOG")
    if not path:
        return
    rec = {
        "ts": int(time.time()), "tool": tool, "argv": [tool] + list(args[:20]),
        "reason": reason, "mode": mode, "blocked": blocked,
        "cwd": os.getcwd(), "pid": os.getpid(),
    }
    try:
        with open(path, "a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def find_real(tool):
    shim = os.environ.get("HARNESS_POLICY_SHIM_DIR", "")
    shim_real = os.path.realpath(shim) if shim else ""
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry:
            continue
        if shim_real and (entry == shim or os.path.realpath(entry) == shim_real):
            continue
        cand = Path(entry) / tool
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def exec_real(tool, args):
    real = find_real(tool)
    if not real:
        sys.stderr.write(f"harness policy: real binary not found for {tool}\n")
        sys.exit(127)
    try:
        os.execv(real, [real] + list(args))
    except OSError as e:
        sys.stderr.write(f"harness policy: cannot exec {tool}: {e}\n")
        sys.exit(127)


def main():
    tool = Path(sys.argv[0]).name
    args = sys.argv[1:]
    blocked = blocked_tools()
    reason = needs_guard(tool, args, blocked)
    if reason:
        mode = os.environ.get("HARNESS_POLICY_MODE", "enforce").lower()
        if mode == "off":
            exec_real(tool, args)
        if not called_by_effect():
            block = mode != "audit"
            log_violation(tool, args, reason, mode, block)
            if block:
                sys.stderr.write(
                    f"harness policy: direct {tool} blocked ({reason}); "
                    f"use effect.py --key <key> -- <command>\n"
                )
                sys.exit(126)
    exec_real(tool, args)


if __name__ == "__main__":
    main()
