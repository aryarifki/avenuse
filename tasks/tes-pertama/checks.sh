#!/usr/bin/env bash
# harness-owned acceptance check; agent must not edit this file
set -u
test -f report.txt && [ "$(tr -d '[:space:]' < report.txt)" = "hasil=42" ]
