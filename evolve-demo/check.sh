#!/usr/bin/env bash
set -u
out=$(python3 main.py 2>/dev/null | tr -d '[:space:]')
case "$out" in
  235711|2,3,5,7,11) exit 0 ;;
  *) echo "got: $out" >&2; exit 1 ;;
esac