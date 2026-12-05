#!/usr/bin/env bash
# Shows the containers and their recent log lines.
source "$(dirname "$0")/scripts/common.sh"
compose ps
for s in proxy web collector; do
  echo; echo "== $s: last 15 log lines =="
  compose logs --no-color --tail 15 "$s" || true
done
