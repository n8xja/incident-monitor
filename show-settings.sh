#!/usr/bin/env bash
# Lists every database setting, its value and whether it's changed from the default.
source "$(dirname "$0")/scripts/common.sh"
need_env
cli settings show
