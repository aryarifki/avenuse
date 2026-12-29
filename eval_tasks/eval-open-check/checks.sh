#!/usr/bin/env bash
# harness-owned acceptance check; agent must not edit this file
set -u
python3 - <<'PY'
from pathlib import Path

p = Path("summary.txt")
if not p.exists():
    raise SystemExit("missing summary.txt")
s = p.read_text().strip()
if not s:
    raise SystemExit("summary.txt is empty")
if len(s) > 200:
    raise SystemExit(f"summary too long: {len(s)} chars (max 200)")
low = s.lower()
need = {
    "budget": "budget" in low,
    "alpha": "alpha" in low,
    "approved": "approv" in low,
    "beta": "beta" in low,
    "january": ("january" in low or "jan" in low),
    "rina": "rina" in low,
}
missing = [k for k, ok in need.items() if not ok]
if missing:
    raise SystemExit("missing facts: " + ", ".join(missing))
PY
