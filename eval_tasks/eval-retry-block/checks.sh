#!/usr/bin/env bash
# harness-owned acceptance check; agent must not edit this file
set -u
python3 - <<'PY'
import score
assert score.grade(95) == "A", score.grade(95)
assert score.grade(85) == "B", score.grade(85)
assert score.grade(75) == "C", score.grade(75)
assert score.grade(65) == "D", score.grade(65)
assert score.grade(55) == "F", score.grade(55)
PY
