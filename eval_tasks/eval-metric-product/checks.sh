#!/usr/bin/env bash
# harness-owned acceptance check; agent must not edit this file
set -u
python3 - <<'PY'
import re
from pathlib import Path

p = Path("answer.txt")
if not p.exists():
    raise SystemExit("missing answer.txt")
parts = p.read_text().split()
if len(parts) != 2 or not all(re.fullmatch(r"[0-9]+", x) for x in parts):
    raise SystemExit("answer.txt must contain exactly two positive integers")
a, b = map(int, parts)
if a <= 0 or b <= 0 or a + b != 100:
    raise SystemExit(f"invalid pair: a={a} b={b} (need positive, sum 100)")
print(a * b)
PY
