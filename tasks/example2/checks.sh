#!/usr/bin/env bash
# harness-owned acceptance check; agent must not edit this file
set -u
test -f create.py && [ "$(python3 create.py 2>/dev/null | tr -d '[:space:]')" = "55" ]
