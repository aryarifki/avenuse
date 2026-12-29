#!/usr/bin/env bash
# harness-owned acceptance check; agent must not edit this file
set -u
out="$(python3 calc.py)"
[ "$out" = "sum=5 mean=2.33" ] || { echo "unexpected output: $out"; exit 1; }
python3 - <<'PY'
import calc
assert calc.add(2, 3) == 5, calc.add(2, 3)
assert abs(calc.mean([2, 4, 6]) - 4.0) < 1e-9, calc.mean([2, 4, 6])
PY
