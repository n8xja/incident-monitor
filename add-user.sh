#!/usr/bin/env bash
# Manage accounts from the server. Examples:
#   bash add-user.sh add alice --role admin        (asks for a password)
#   bash add-user.sh add bob --role viewer
#   bash add-user.sh list
#   bash add-user.sh reset-password alice | reset-mfa alice | unlock alice
#   bash add-user.sh disable alice | enable alice | remove alice
#   bash add-user.sh roles alice --role viewer
source "$(dirname "$0")/scripts/common.sh"
need_env
if [ $# -eq 0 ]; then sed -n '2,9p' "$0"; exit 0; fi
cli user "$@"
