#!/usr/bin/env bash
# harness-owned acceptance check; agent must not edit this file
set -u
test -f evidence.txt && [ "$(tr -d '[:space:]' < evidence.txt)" = "ok" ]
