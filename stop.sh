#!/usr/bin/env bash
# Stops everything. Your data stays in data/.
source "$(dirname "$0")/scripts/common.sh"
compose down
