#!/usr/bin/env bash
# harness-owned acceptance check; agent must not edit this file
set -u
test -f parse.py
out="$(python3 parse.py)"
[ "$out" = "ERROR=2 INFO=2 total=22" ] || { echo "unexpected stdout: $out"; exit 1; }
test -f totals.txt
line="$(cat totals.txt)"
[ "$line" = "ERROR=2 INFO=2 total=22" ] || { echo "unexpected totals.txt: $line"; exit 1; }
