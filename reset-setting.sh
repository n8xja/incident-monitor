#!/usr/bin/env bash
# Puts one setting back to its default, e.g. if a change locked you out:  bash reset-setting.sh session_idle_min
source "$(dirname "$0")/scripts/common.sh"
need_env
if [ $# -ne 1 ]; then echo "Usage: bash reset-setting.sh SETTING_NAME   (names: bash show-settings.sh)"; exit 1; fi
cli settings reset "$1"
