#!/usr/bin/env python3
"""Durable harness around `opencode run` (recovery, idempotent effects, contract integrity).

Task dir layout:
  task.json      objective, constraints, acceptance, budget, delivery
  checks.sh      acceptance check command (harness-owned, agent may not edit)
  state.json     durable task state (written by harness)
  events.jsonl   append-only event history
  effects.json   durable idempotency ledger for outward effects (effect.py)
  logs/          per-turn stdout/stderr logs (retained, see task.retention)
  effect_logs/   full output of effect.py commands (retained)
  work/          agent cwd
"""
import argparse, hashlib, json, os, re, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path

from effect import reconcile_pending, unresolved_keys
from enforce import DEFAULT_BLOCKED_TOOLS, SHELL_TOOLS

OPENCODE = os.environ.get("HARNESS_OPENCODE", "/root/.opencode/bin/opencode")
EFFECT = str(Path(__file__).resolve().with_name("effect.py"))
DEFAULT_MODEL = os.environ.get("HARNESS_MODEL") or os.environ.get("OPENCODE_MODEL")
GUARD = str(Path(__file__).resolve().with_name("enforce.py"))
POLICY_MODES = ("enforce", "strict", "audit", "off")
MAX_TAIL = 2000  # token budget: keep check output capped
STATE_SECTIONS = ("confirmed", "rejected", "next", "unverified")
MAX_ITEMS = 8  # bound state size -> bound prompt size
TOKEN_KEYS = ("input", "output", "reasoning", "cache_read", "cache_write")
DEFAULT_KEEP_TURNS = 20

# Streaming capability is probed once per model and cached so a run never
# re-probes the same model. Non-streaming models (e.g. some gateway/VL models)
# emit no parseable step_finish token event; the harness then degrades
# honestly instead of recording 0 as if the provider did nothing.
# Probe cache lives persistently inside /root/harness (.cache/streaming_probe.json);
# an old cache at /tmp/opencode/streaming_probe.json is migrated on first load.
HARNESS_ROOT = Path(__file__).resolve().parent
STREAMING_PROBE_FILE = HARNESS_ROOT / ".cache" / "streaming_probe.json"
STREAMING_PROBE_LEGACY = Path("/tmp/opencode") / "streaming_probe.json"
STREAMING_PROBE_PROMPT = "Reply with exactly: ok"
DEFAULT_KEEP_EFFECT_LOGS = 50
DEFAULT_MAX_LOG_MB = 32.0
CONTRACT_FILES = (("checks.sh", "checks_sha256"), ("task.json", "task_sha256"))
SNAPSHOT_FILES = ("checks.sh", "task.json", "state.json", "events.jsonl")


def load(p, default):
    p = Path(p)
    return json.loads(p.read_text()) if p.exists() else default


def file_sha256(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return "missing"


def contract_snapshot(task_dir):
    return {key: file_sha256(Path(task_dir) / name)
            for name, key in CONTRACT_FILES}


def ensure_contract(task_dir, state):
    """Record hashes of harness-owned contract files on first start."""
    c = state.get("contract")
    if not isinstance(c, dict) or not all(c.get(key) for _, key in CONTRACT_FILES):
        state["contract"] = contract_snapshot(task_dir)
        return True
    return False


def verify_contract(task_dir, work, state, snapshot=None):
    """Return a list of integrity violations (empty = intact)."""
    task_dir = Path(task_dir)
    contract = state.get("contract") or {}
    violations = []
    for name, key in CONTRACT_FILES:
        expected = contract.get(key)
        if expected is not None and file_sha256(task_dir / name) != expected:
            violations.append(f"{name} modified")
    fake = Path(work) / "checks.sh"
    if fake.exists() or fake.is_symlink():
        violations.append("work/checks.sh created (fake check)")
    if snapshot is not None:
        for name, before in snapshot.items():
            if file_sha256(task_dir / name) == before:
                continue
            if not any(v.startswith(f"{name} ") for v in violations):
                violations.append(f"{name} modified during turn")
    return violations


def record_contract_violation(task_dir, events, state, violations, phase):
    state["in_progress"] = None
    state["recovery"] = None
    state["check_exit"] = None
    state["check_tail"] = f"contract violation ({phase}): " + "; ".join(violations)
    append_event(events, {
        "ts": int(time.time()), "type": "contract_violation",
        "attempt": state.get("attempt", 0), "phase": phase,
        "violations": violations,
    })
    record_stop(events, state, "contract_violation", "; ".join(violations))
    save(Path(task_dir) / "state.json", state)


def policy_config(task):
    p = task.get("policy") if isinstance(task.get("policy"), dict) else {}
    mode = str(p.get("mode", "enforce")).lower()
    if mode not in POLICY_MODES:
        mode = "enforce"
    tools = p.get("blocked_tools")
    if isinstance(tools, list):
        blocked = [str(x).strip() for x in tools if str(x).strip()]
        if not blocked:
            blocked = list(DEFAULT_BLOCKED_TOOLS)
    else:
        blocked = list(DEFAULT_BLOCKED_TOOLS)
    return mode, blocked


def setup_policy_env(task, task_dir, env):
    """Create a per-turn PATH shim dir enforcing direct network policy."""
    mode, blocked = policy_config(task)
    if mode == "off":
        return None
    base = Path("/tmp/opencode")
    shim_dir = Path(tempfile.mkdtemp(
        prefix="harness-policy-", dir=str(base) if base.is_dir() else None))
    for name in sorted(set(blocked) | set(SHELL_TOOLS)):
        (shim_dir / name).symlink_to(GUARD)
    env["HARNESS_POLICY_MODE"] = mode
    env["HARNESS_POLICY_LOG"] = str(Path(task_dir) / "policy_violations.jsonl")
    env["HARNESS_POLICY_SHIM_DIR"] = str(shim_dir)
    env["HARNESS_POLICY_BLOCKED"] = ",".join(blocked)
    old_path = env.get("PATH", "")
    env["PATH"] = f"{shim_dir}{os.pathsep}{old_path}" if old_path else str(shim_dir)
    return shim_dir


def drain_policy_violations(task_dir, state):
    p = Path(task_dir) / "policy_violations.jsonl"
    offset = int(state.get("policy_log_offset", 0) or 0)
    if not p.exists():
        return []
    try:
        data = p.read_bytes()
    except OSError:
        return []
    if len(data) < offset:
        offset = 0
    new = data[offset:]
    state["policy_log_offset"] = len(data)
    hits = []
    for line in new.decode(errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            rec = {"raw": line}
        if isinstance(rec, dict):
            hits.append(rec)
    return hits


def record_policy_violation(task_dir, events, state, hits):
    tools = sorted({str(h.get("tool", "?")) for h in hits})
    reason = "direct effect policy violation: " + ", ".join(tools)
    state["in_progress"] = None
    state["recovery"] = None
    state["check_exit"] = None
    state["check_tail"] = f"policy violation: {reason}"
    record_stop(events, state, "policy_violation", reason)
    save(Path(task_dir) / "state.json", state)


def save(p, obj):
    p = Path(p)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(p)


def tail(s, n=MAX_TAIL):
    s = s.strip()
    return s[-n:]


def fresh_state():
    return {
        "status": "running", "attempt": 0, "session_id": None,
        "started_at": None, "deadline_at": None, "stop_reason": None,
        "confirmed": [], "rejected": [], "next": [], "unverified": [],
        "check_exit": None, "check_hash": None, "check_tail": "",
        "stall": 0,
        "tokens": {"input": 0, "output": 0, "reasoning": 0,
                   "cache_read": 0, "cache_write": 0, "cost": 0.0},
        "in_progress": None, "recovery": None, "contract": None,
        "policy_log_offset": 0,
        "model": None, "model_streaming": None,
        "turns_without_token": 0, "any_token_event": False,
    }


def normalize_state(state):
    base = fresh_state()
    if not isinstance(state, dict):
        return base
    for k, v in base.items():
        state.setdefault(k, v)
    for k in TOKEN_KEYS + ("cost",):
        state["tokens"].setdefault(k, 0.0 if k == "cost" else 0)
    return state


def build_prompt(task, state, check_tail, pending_effects=None):
    def bullets(xs, empty="-"):
        return "\n".join(f"- {x}" for x in xs) if xs else empty

    recovery = state.get("recovery")
    rec_block = ""
    if recovery:
        pending = (pending_effects if pending_effects is not None
                   else recovery.get("pending_effects", []))
        rec_block = f"""
RECOVERY (previous turn outcome_unknown)
reason: {recovery.get('reason', 'unknown')}
pending effects: {', '.join(pending) if pending else '(none in ledger)'}
Inspect existing files/effect status before acting; never blindly repeat an effect key.
"""
    elif pending_effects:
        rec_block = f"""
PENDING EFFECTS (unresolved; do not repeat):
{', '.join(pending_effects)}
"""

    prev_attempt_note = ""
    if state.get("attempt", 0) > 0:
        prev_attempt_note = (
            f"\nPREVIOUS ATTEMPT ({state['attempt']} so far, exit={state.get('check_exit')}):\n"
            f"{(check_tail or '(no check output yet)')[:300]}\n"
            "Do not repeat the same fix; change one thing and verify.\n"
        )

    return f"""You are executing one bounded turn of a delegated task.

CONTRACT
objective: {task['objective']}
constraints:
{bullets(task.get('constraints', []))}
acceptance:
{bullets(task.get('acceptance', []))}

RULES
- Work only in the current directory (`work/`). `checks.sh` is at `../checks.sh`:
  it is harness-owned and runs automatically after your reply. You may read it
  if needed, but do not create, edit, or run it.
- Do not search or scan outside the current directory (no `find /`, no recursive
  listing of `..` or `/`).
- Do one coherent step toward acceptance, then finish your reply with a short
  YAML block: confirmed / rejected / next / unverified (one item per line).
- Do not re-investigate rejected hypotheses.
- Harness-owned files (checks.sh, task.json, state.json, events.jsonl) must not
  be modified, and do not create work/checks.sh; integrity violation fails the task.
- Actions with external effects (network write, PR, message, anything outside
  work/) must use:
  `python3 {EFFECT} --key <stable-key> [--reconcile '<cmd>'] -- <command...>`
  Reconcile exit codes: 0=already applied, 3=confirmed absent, other=unknown.
  Never retry an unresolved key; the wrapper refuses with exit 4.
  Direct network/package tools (curl, wget, git push/fetch, etc.) are blocked
  and logged by policy; only commands inside the effect.py wrapper may use them.

STATE (from previous turns; trust only 'confirmed')
confirmed:
{bullets(state['confirmed'])}
rejected hypotheses:
{bullets(state['rejected'])}
next:
{bullets(state['next'])}
unverified:
{bullets(state['unverified'])}

LAST CHECK (exit={state.get('check_exit')}):
{check_tail or '(none yet)'}
{prev_attempt_note}
{rec_block}"""


def parse_stream(stdout):
    """Parse `opencode run --format json` lines: text, sessionID, tokens.

    Returns (text, session, tokens, step_finish_count). step_finish_count is the
    number of parseable token events; 0 means the model emitted no measurable
    token event (non-streaming or unparseable provider output).
    """
    text, session, tokens = [], None, {"input": 0, "output": 0, "reasoning": 0,
                                       "cache_read": 0, "cache_write": 0, "cost": 0.0}
    step_finish_count = 0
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
            step_finish_count += 1
            t = part.get("tokens") or {}
            tokens["input"] += t.get("input", 0)
            tokens["output"] += t.get("output", 0)
            tokens["reasoning"] += t.get("reasoning", 0)
            c = t.get("cache") or {}
            tokens["cache_read"] += c.get("read", 0)
            tokens["cache_write"] += c.get("write", 0)
            tokens["cost"] += part.get("cost", 0) or 0
    return "\n".join(text), session, tokens, step_finish_count


def load_streaming_cache():
    try:
        return json.loads(STREAMING_PROBE_FILE.read_text())
    except (OSError, ValueError):
        pass
    # Migrasi isi cache lama dari /tmp/opencode ke lokasi persisten di dalam
    # harness, bila berkas baru belum ada.
    try:
        legacy = json.loads(STREAMING_PROBE_LEGACY.read_text())
    except (OSError, ValueError):
        return {}
    if isinstance(legacy, dict):
        save_streaming_cache(legacy)
    return legacy


def save_streaming_cache(cache):
    STREAMING_PROBE_FILE.parent.mkdir(parents=True, exist_ok=True)
    save(STREAMING_PROBE_FILE, cache)


def probe_streaming(model):
    """Return True if `model` emits parseable step_finish token events.

    Probed once per model; result cached in STREAMING_PROBE_FILE so subsequent
    runs never re-probe the same model. A failed/unreachable probe defaults to
    streaming=True so a single bad probe never blocks a run.
    """
    cache = load_streaming_cache()
    entry = cache.get(model)
    if isinstance(entry, dict) and "streaming" in entry:
        return bool(entry["streaming"])
    probe_dir = Path(tempfile.mkdtemp(prefix="stream-probe-"))
    try:
        (probe_dir / "work").mkdir()
        (probe_dir / "task.json").write_text(json.dumps({
            "id": "stream-probe",
            "agent": "min",
            "objective": STREAMING_PROBE_PROMPT,
            "constraints": [],
            "acceptance": [],
            "budget": {"attempts": 1, "tokens": 2000, "turn_tokens": 2000, "minutes": 1},
        }))
        checks = probe_dir / "checks.sh"
        checks.write_text("#!/usr/bin/env bash\nexit 0\n")
        checks.chmod(0o755)
        cmd = [OPENCODE, "run", "--standalone", "--format", "json",
               "--title", "stream-probe", "--model", model, "--agent", "min",
               STREAMING_PROBE_PROMPT]
        try:
            p = subprocess.run(cmd, cwd=str(probe_dir / "work"),
                               capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            entry = {"streaming": False, "probed_at": int(time.time()),
                     "token_events": 0, "reason": "probe_timeout"}
            cache[model] = entry
            save_streaming_cache(cache)
            return False
        _, _, _toks, n_event = parse_stream(p.stdout or "")
        streaming = n_event > 0
        entry = {"streaming": streaming, "probed_at": int(time.time()),
                 "token_events": int(n_event), "rc": p.returncode}
        cache[model] = entry
        save_streaming_cache(cache)
        return streaming
    except Exception:
        # Never let a probe failure block a real run; assume streaming.
        return True
    finally:
        shutil.rmtree(probe_dir, ignore_errors=True)


def parse_state_block(text):
    """Pull the agent's trailing confirmed/rejected/next/unverified YAML block."""
    out = {k: [] for k in STATE_SECTIONS}
    rx = re.compile(r"^(%s):[ \t]*$" % "|".join(STATE_SECTIONS), re.I)
    cur = None
    for line in text.splitlines():
        s = line.strip()
        if rx.match(s):
            cur = s.split(":")[0].lower()
            continue
        if cur and s.startswith("-"):
            item = s[1:].strip()
            if item and len(out[cur]) < MAX_ITEMS:
                out[cur].append(item)
        elif cur and s and not s.startswith("-"):
            if not line.startswith((" ", "\t")):
                cur = None
    return out


def run_checks(task_dir, work):
    try:
        p = subprocess.run(["bash", str(task_dir / "checks.sh")], cwd=work,
                           capture_output=True, text=True, timeout=120)
        out = (p.stdout + p.stderr)
        return p.returncode, tail(out)
    except subprocess.TimeoutExpired:
        return 124, "checks.sh timeout"


def run_agent_turn(cmd, work, env, timeout, log_dir, attempt, turn_limit=None):
    """Stream one opencode turn durably and stop early on a turn token limit."""
    import threading
    log_dir.mkdir(exist_ok=True)
    out_path = log_dir / f"turn-{attempt:03d}.stdout.jsonl"
    err_path = log_dir / f"turn-{attempt:03d}.stderr.log"
    out_path.write_bytes(b"")
    err_path.write_bytes(b"")
    timed_out = False
    budget_exceeded = False
    try:
        proc = subprocess.Popen(cmd, cwd=work, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                start_new_session=True)
        turn_tokens = [0]

        def read_stdout():
            with open(out_path, "ab", buffering=0) as out_f:
                for raw in iter(proc.stdout.readline, b""):
                    out_f.write(raw)
                    line = raw.decode(errors="replace").strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    if ev.get("type") == "step_finish":
                        t = (ev.get("part") or {}).get("tokens") or {}
                        c = t.get("cache") or {}
                        turn_tokens[0] += sum(t.get(k, 0) for k in ("input", "output", "reasoning") if isinstance(t.get(k, 0), (int, float)))
                        turn_tokens[0] += sum(c.get(k, 0) for k in ("read", "write") if isinstance(c.get(k, 0), (int, float)))
                        if turn_limit is not None and turn_tokens[0] > turn_limit:
                            try:
                                os.killpg(proc.pid, signal.SIGKILL)
                            except (ProcessLookupError, PermissionError):
                                proc.kill()
                            return

        def read_stderr():
            with open(err_path, "ab", buffering=0) as err_f:
                for raw in iter(proc.stderr.readline, b""):
                    err_f.write(raw)

        out_thread = threading.Thread(target=read_stdout, daemon=True)
        err_thread = threading.Thread(target=read_stderr, daemon=True)
        out_thread.start(); err_thread.start()
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            rc = 124
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill(); proc.wait()
        else:
            if turn_limit is not None and turn_tokens[0] > turn_limit:
                budget_exceeded = True
        out_thread.join(timeout=1)
        err_thread.join(timeout=1)
        if timed_out:
            rc = 124
        elif turn_limit is not None and turn_tokens[0] > turn_limit:
            budget_exceeded = True
            rc = 124
    except OSError as e:
        err_path.write_text(f"spawn failed: {e}")
        return "", f"spawn failed: {e}", 127, False, out_path, False
    stdout = out_path.read_text(errors="replace")
    stderr = err_path.read_text(errors="replace")
    return stdout, stderr, rc, timed_out, out_path, budget_exceeded


def append_event(events, ev):
    with open(events, "a") as f:
        f.write(json.dumps(ev) + "\n")


def record_stop(events, state, status, reason):
    state["status"] = status
    state["stop_reason"] = reason
    ev = {"ts": int(time.time()), "type": "stop", "status": status,
          "reason": reason, "attempt": state.get("attempt", 0)}
    if state.get("started_at"):
        ev["elapsed_secs"] = round(time.time() - state["started_at"], 1)
    append_event(events, ev)


def prune_logs(task_dir, keep_turns=DEFAULT_KEEP_TURNS,
               keep_effect_logs=DEFAULT_KEEP_EFFECT_LOGS,
               max_mb=DEFAULT_MAX_LOG_MB):
    """Prune old per-turn and effect logs. Never touches events.jsonl."""
    task_dir = Path(task_dir)
    removed = []

    def unlink(p):
        try:
            p.unlink()
            removed.append(str(p.relative_to(task_dir)))
        except OSError:
            pass

    log_dir = task_dir / "logs"
    if log_dir.is_dir():
        groups = {}
        for p in log_dir.iterdir():
            if not p.is_file():
                continue
            m = re.match(r"^turn-(\d+)\.", p.name)
            if m:
                groups.setdefault(int(m.group(1)), []).append(p)
        kt = max(0, int(keep_turns))
        keep = set(sorted(groups)[-kt:]) if kt else set()
        for attempt, files in groups.items():
            if attempt not in keep:
                for p in files:
                    unlink(p)

    eff_dir = task_dir / "effect_logs"
    if eff_dir.is_dir():
        files = sorted((p for p in eff_dir.iterdir() if p.is_file()),
                       key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
        for p in files[max(0, int(keep_effect_logs)):]:
            unlink(p)

    if max_mb and max_mb > 0:
        remaining = []
        for d in (log_dir, eff_dir):
            if d.is_dir():
                remaining.extend(p for p in d.iterdir() if p.is_file())
        remaining.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
        limit = int(float(max_mb) * 1024 * 1024)
        used = 0
        kept_any = False
        for p in remaining:
            try:
                size = p.stat().st_size
            except OSError:
                continue
            if kept_any and used + size > limit:
                unlink(p)
            else:
                used += size
                kept_any = True
    return removed


def retention_config(task):
    r = task.get("retention") or {}

    def pick(name, default, cast):
        try:
            return cast(r.get(name, default))
        except (TypeError, ValueError):
            return default

    return (pick("keep_turns", DEFAULT_KEEP_TURNS, int),
            pick("keep_effect_logs", DEFAULT_KEEP_EFFECT_LOGS, int),
            pick("max_mb", DEFAULT_MAX_LOG_MB, float))


def run_recovery(task_dir, work, state, events):
    """Reconcile an ambiguous previous turn before spending another agent turn."""
    rec = state.get("recovery") or {}
    violations = verify_contract(task_dir, work, state)
    if violations:
        record_contract_violation(task_dir, events, state, violations, "recovery")
        return True
    resolved = reconcile_pending(task_dir)
    pending = unresolved_keys(task_dir)
    code, ctail = run_checks(task_dir, work)
    chash = hashlib.sha256(ctail.encode()).hexdigest()[:16]

    rec["reconciled"] = True
    rec["reconcile_results"] = resolved
    rec["pending_effects"] = pending
    state["recovery"] = rec
    state["check_exit"], state["check_tail"] = code, ctail

    if code == 0:
        state["status"] = "success"
        state["check_hash"] = chash
        state["recovery"] = None
        state["in_progress"] = None
        append_event(events, {
            "ts": int(time.time()), "type": "recovery", "outcome": "success",
            "attempt": state["attempt"], "exit": 0, "hash": chash,
            "effects": resolved,
        })
        save(task_dir / "state.json", state)
        return True

    if not rec.get("stall_counted"):
        if chash == state.get("check_hash"):
            state["stall"] += 1
        else:
            state["stall"] = 0
            state["check_hash"] = chash
        rec["stall_counted"] = True
        state["recovery"] = rec
    append_event(events, {
        "ts": int(time.time()), "type": "recovery", "outcome": "still_failing",
        "attempt": state["attempt"], "exit": code, "hash": chash,
        "effects": resolved, "pending_effects": pending,
    })
    save(task_dir / "state.json", state)
    return False


def preflight(task_dir, task):
    """Validate configuration cheaply before any model process is started."""
    errors = []
    task_dir = Path(task_dir)
    if not isinstance(task, dict):
        return ["task.json must contain a JSON object"]
    for name in ("id", "objective", "acceptance"):
        if name not in task or task[name] in (None, "", []):
            errors.append(f"missing required field: {name}")
    if not (task_dir / "checks.sh").is_file():
        errors.append("missing checks.sh")
    work = task_dir / "work"
    if work.exists() and not work.is_dir():
        errors.append("work is not a directory")
    budget = task.get("budget")
    if budget is not None:
        if not isinstance(budget, dict):
            errors.append("budget must be an object")
        else:
            for name in ("attempts", "tokens", "turn_tokens", "stall", "minutes", "total_minutes"):
                if name in budget:
                    value = budget[name]
                    if isinstance(value, bool) or not isinstance(value, (int, float)):
                        errors.append(f"budget.{name} must be a number")
                    elif value < 0:
                        errors.append(f"budget.{name} must be non-negative")
    retention = task.get("retention")
    if retention is not None:
        if not isinstance(retention, dict):
            errors.append("retention must be an object")
        else:
            for name in ("keep_turns", "keep_effect_logs"):
                if name in retention:
                    value = retention[name]
                    if isinstance(value, bool) or not isinstance(value, int):
                        errors.append(f"retention.{name} must be an integer")
                    elif value < 0:
                        errors.append(f"retention.{name} must be non-negative")
            if "max_mb" in retention:
                value = retention["max_mb"]
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    errors.append("retention.max_mb must be a number")
                elif value < 0:
                    errors.append("retention.max_mb must be non-negative")
    return errors


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("task_dir")
    ap.add_argument("--reset", action="store_true", help="discard state.json and events")
    args = ap.parse_args()

    task_dir = Path(args.task_dir).resolve()
    task = load(task_dir / "task.json", None)
    if task is None:
        sys.exit(f"missing {task_dir / 'task.json'}")
    preflight_errors = preflight(task_dir, task)
    if preflight_errors:
        events = task_dir / "events.jsonl"
        state = normalize_state(load(task_dir / "state.json", None))
        state["status"] = "contract"
        state["stop_reason"] = "preflight_failed: " + "; ".join(preflight_errors)
        state["in_progress"] = None
        state["recovery"] = None
        append_event(events, {"ts": int(time.time()), "type": "stop",
                              "status": "contract", "reason": state["stop_reason"],
                              "attempt": state.get("attempt", 0),
                              "preflight_errors": preflight_errors})
        save(task_dir / "state.json", state)
        print(json.dumps({"status": "contract", "stop_reason": state["stop_reason"],
                          "preflight_errors": preflight_errors}))
        sys.exit(1)
    work = task_dir / "work"
    work.mkdir(exist_ok=True)
    events = task_dir / "events.jsonl"

    if args.reset:
        for f in ("state.json", "events.jsonl", "effects.json", "effects.lock",
                  "policy_violations.jsonl"):
            (task_dir / f).unlink(missing_ok=True)

    state = normalize_state(load(task_dir / "state.json", None))
    if state["status"] == "success":
        print("already success"); return
    if ensure_contract(task_dir, state):
        save(task_dir / "state.json", state)
    violations = verify_contract(task_dir, work, state)
    if violations:
        record_contract_violation(task_dir, events, state, violations, "startup")
        print(json.dumps({"final": state["status"], "attempts": state["attempt"],
                          "violations": violations}, indent=2))
        sys.exit(1)

    # Harness died mid-turn: mark the turn ambiguous, then reconcile state/checks
    # before invoking the agent again.
    if state.get("in_progress"):
        prev = state["in_progress"] or {}
        prev_attempt = prev.get("attempt", state["attempt"])
        state["in_progress"] = None
        state["recovery"] = {
            "reason": f"harness interrupted during attempt {prev_attempt}",
            "from_attempt": prev_attempt,
            "reconciled": False,
            "pending_effects": unresolved_keys(task_dir),
            "stall_counted": False,
            "ts": int(time.time()),
        }
        append_event(events, {
            "ts": int(time.time()), "type": "recovery_needed",
            "reason": state["recovery"]["reason"], "attempt": state["attempt"],
            "pending_effects": state["recovery"]["pending_effects"],
        })
        save(task_dir / "state.json", state)

    budget = task.get("budget") or {}
    max_attempts = budget.get("attempts", 8)
    max_tokens = budget.get("tokens", 50000)
    turn_tokens = budget.get("turn_tokens")
    if turn_tokens is not None:
        try:
            turn_tokens = int(turn_tokens)
        except (TypeError, ValueError):
            turn_tokens = None
    max_stall = budget.get("stall", 3)
    minutes = budget.get("minutes", 30)  # per-turn timeout
    total_minutes = budget.get("total_minutes", minutes)  # whole-task deadline
    keep_turns, keep_effect_logs, max_log_mb = retention_config(task)

    # Preflight: probe streaming capability once per model (cached). Marks the
    # model in state so runs know whether token events are measurable.
    model = task.get("model") or DEFAULT_MODEL
    state["model"] = model
    if model:
        try:
            state["model_streaming"] = probe_streaming(model)
        except Exception:
            state["model_streaming"] = True
        save(task_dir / "state.json", state)

    now = int(time.time())
    if not state.get("started_at"):
        state["started_at"] = now
    if total_minutes and total_minutes > 0:
        state["deadline_at"] = int(state["started_at"] + total_minutes * 60)
    else:
        state["deadline_at"] = None

    while True:
        if state.get("recovery") and not state["recovery"].get("reconciled"):
            if run_recovery(task_dir, work, state, events):
                break

        if state.get("deadline_at") and time.time() >= state["deadline_at"]:
            record_stop(events, state, "budget", "time_budget_exceeded")
            break
        total = sum(state["tokens"][k] for k in TOKEN_KEYS)
        if state["attempt"] >= max_attempts:
            record_stop(events, state, "budget", "attempts_exhausted")
            break
        if total >= max_tokens:
            record_stop(events, state, "budget", "token_budget_exceeded")
            break
        if state["stall"] >= max_stall:
            record_stop(events, state, "stall", "stall_limit_reached")
            break

        violations = verify_contract(task_dir, work, state)
        if violations:
            record_contract_violation(task_dir, events, state, violations, "pre_turn")
            break

        state["attempt"] += 1
        pending = unresolved_keys(task_dir)
        prompt = build_prompt(task, state, state["check_tail"], pending)
        cmd = [OPENCODE, "run", "--standalone", "--format", "json",
               "--title", task.get("id", task_dir.name)]
        if task.get("model"):
            cmd += ["--model", task["model"]]
        elif DEFAULT_MODEL:
            cmd += ["--model", DEFAULT_MODEL]
        if task.get("agent"):
            cmd += ["--agent", task["agent"]]
        if state["session_id"]:
            cmd += ["--session", state["session_id"]]
        cmd.append(prompt)

        # Durable marker BEFORE the turn so a crash is recoverable, not silently retried.
        state["in_progress"] = {"attempt": state["attempt"], "started_at": int(time.time())}
        save(task_dir / "state.json", state)
        pre_turn_snapshot = {name: file_sha256(task_dir / name)
                             for name in SNAPSHOT_FILES}

        env = os.environ.copy()
        env["HARNESS_TASK_DIR"] = str(task_dir)
        env["HARNESS_EFFECT"] = EFFECT
        shim_dir = setup_policy_env(task, task_dir, env)

        t0 = time.time()
        turn_timeout = minutes * 60
        if state.get("deadline_at"):
            turn_timeout = min(turn_timeout, max(0.1, state["deadline_at"] - time.time()))
        try:
            stdout, stderr, rc, timed_out, out_path, budget_exceeded = run_agent_turn(
                cmd, work, env, turn_timeout, task_dir / "logs", state["attempt"], turn_tokens)
        finally:
            if shim_dir:
                shutil.rmtree(shim_dir, ignore_errors=True)
        try:
            log_ref = str(out_path.relative_to(task_dir))
        except ValueError:
            log_ref = str(out_path)

        text, session, toks, n_event = parse_stream(stdout)
        if session:
            state["session_id"] = session
        if n_event > 0:
            state["any_token_event"] = True
        else:
            state["turns_without_token"] = int(state.get("turns_without_token", 0)) + 1
        new_state = parse_state_block(text)
        for k in STATE_SECTIONS:
            merged = (new_state[k] + [x for x in state[k] if x not in new_state[k]])
            state[k] = merged[:MAX_ITEMS]
        for k in state["tokens"]:
            state["tokens"][k] += toks.get(k, 0)

        if turn_tokens is not None:
            turn_total = sum(toks.get(k, 0) for k in TOKEN_KEYS)
            if budget_exceeded or turn_total > turn_tokens:
                state["in_progress"] = None
                state["recovery"] = None
                state["check_exit"] = None
                state["check_tail"] = (
                    f"turn token budget exceeded: used {turn_total}, limit {turn_tokens}"
                )
                append_event(events, {
                    "ts": int(time.time()), "type": "turn",
                    "attempt": state["attempt"], "rc": rc, "outcome": "turn_token_budget_exceeded",
                    "session": state["session_id"], "exit": None, "hash": None,
                    "tokens": toks, "secs": round(time.time() - t0, 1),
                    "timed_out": timed_out, "log": log_ref,
                    "turn_tokens_used": turn_total, "turn_tokens_limit": turn_tokens,
                    "reply_tail": tail(text, 500),
                })
                record_stop(events, state, "budget", "turn_token_budget_exceeded")
                save(task_dir / "state.json", state)
                print(json.dumps({
                    "attempt": state["attempt"], "exit": None,
                    "status": state["status"],
                    "turn_tokens_used": turn_total,
                    "turn_tokens_limit": turn_tokens,
                }))
                break

        violations = verify_contract(task_dir, work, state, pre_turn_snapshot)
        policy_hits = drain_policy_violations(task_dir, state)
        for hit in policy_hits:
            append_event(events, {
                "ts": int(time.time()), "type": "policy_violation",
                "attempt": state["attempt"], "tool": hit.get("tool"),
                "argv": (hit.get("argv") or [])[:20],
                "reason": hit.get("reason"), "mode": hit.get("mode"),
                "blocked": bool(hit.get("blocked")), "cwd": hit.get("cwd"),
            })
        if violations:
            append_event(events, {
                "ts": int(time.time()), "type": "turn", "attempt": state["attempt"],
                "rc": rc, "outcome": "contract_violation",
                "session": state["session_id"], "exit": None, "hash": None,
                "tokens": toks, "secs": round(time.time() - t0, 1),
                "timed_out": timed_out, "log": log_ref,
                "violations": violations, "reply_tail": tail(text, 500),
            })
            record_contract_violation(task_dir, events, state, violations, "post_turn")
            print(json.dumps({"attempt": state["attempt"], "exit": None,
                              "status": state["status"], "violations": violations}))
            break

        policy_mode, _ = policy_config(task)
        if policy_mode == "strict" and policy_hits:
            append_event(events, {
                "ts": int(time.time()), "type": "turn", "attempt": state["attempt"],
                "rc": rc, "outcome": "policy_violation",
                "session": state["session_id"], "exit": None, "hash": None,
                "tokens": toks, "secs": round(time.time() - t0, 1),
                "timed_out": timed_out, "log": log_ref,
                "policy_violations": len(policy_hits),
                "reply_tail": tail(text, 500),
            })
            record_policy_violation(task_dir, events, state, policy_hits)
            print(json.dumps({"attempt": state["attempt"], "exit": None,
                              "status": state["status"],
                              "policy_violations": len(policy_hits)}))
            break

        code, ctail = run_checks(task_dir, work)
        chash = hashlib.sha256(ctail.encode()).hexdigest()[:16]
        state["check_exit"], state["check_tail"] = code, ctail

        ambiguous = ""
        if timed_out:
            ambiguous = "turn timeout (rc=124)"
        elif rc != 0:
            ambiguous = f"opencode rc={rc}"
        elif not session:
            ambiguous = "no session id in output"
        elif not text.strip():
            ambiguous = "empty agent reply"

        if code == 0:
            state["status"] = "success"
            state["stop_reason"] = None
            state["check_hash"] = chash
            state["recovery"] = None
            state["in_progress"] = None
        else:
            if chash == state["check_hash"]:
                state["stall"] += 1
            else:
                state["stall"] = 0
                state["check_hash"] = chash
            if ambiguous:
                state["recovery"] = {
                    "reason": ambiguous,
                    "from_attempt": state["attempt"],
                    "reconciled": False,
                    "pending_effects": unresolved_keys(task_dir),
                    "stall_counted": True,
                    "ts": int(time.time()),
                }
            else:
                state["recovery"] = None
            state["in_progress"] = None

        ev = {"ts": int(time.time()), "type": "turn", "attempt": state["attempt"],
              "rc": rc, "outcome": "outcome_unknown" if ambiguous else "confirmed",
              "session": state["session_id"], "exit": code, "hash": chash,
              "tokens": toks, "secs": round(time.time() - t0, 1),
              "timed_out": timed_out, "log": log_ref,
              "reply_tail": tail(text, 500)}
        if ambiguous:
            ev["unknown_reason"] = ambiguous
        if policy_hits:
            ev["policy_violations"] = len(policy_hits)
        if stderr.strip():
            ev["stderr_tail"] = tail(stderr, 300)
        append_event(events, ev)
        save(task_dir / "state.json", state)
        prune_logs(task_dir, keep_turns, keep_effect_logs, max_log_mb)
        print(json.dumps({"attempt": state["attempt"], "exit": code,
                          "status": state["status"],
                          "tokens": total + sum(toks[k] for k in TOKEN_KEYS)}))
        if state["status"] == "success":
            break
        if stderr and rc not in (0, 124):
            print(tail(stderr, 300), file=sys.stderr)

    # Honest degradation for non-streaming models: a run that never produced a
    # parseable token event is token-unknown even when the task itself
    # succeeded (agent completed the work but the model emitted no measurable
    # token event). Status stays success; tokens are marked unknown and
    # excluded from token/sukses while the count is reported via
    # turns_without_token.
    if int(state.get("attempt", 0) or 0) > 0 and not state.get("any_token_event"):
        if state.get("status") != "success":
            record_stop(events, state, "token_unknown",
                        "no parseable token event in any turn")
        else:
            state["tokens_unknown"] = True
            state["stop_reason"] = state.get("stop_reason") or (
                "sukses tanpa event token; token ditandai unknown")

    save(task_dir / "state.json", state)
    print(json.dumps({"final": state["status"], "attempts": state["attempt"],
                      "tokens": state["tokens"]}, indent=2))
    sys.exit(0 if state["status"] == "success" else 1)


if __name__ == "__main__":
    main()
