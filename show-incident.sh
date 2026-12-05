#!/usr/bin/env bash
# Prints everything stored about one incident and its reports, e.g.:  bash show-incident.sh 42
# (the number is at the end of the incident's page address). Contains no secrets.
source "$(dirname "$0")/scripts/common.sh"
need_env
if [ $# -ne 1 ]; then echo "Usage: bash show-incident.sh NUMBER"; exit 1; fi
cli incident "$1"
