#!/usr/bin/env bash
# Networks allowed to view the map without signing in.
#   bash access-networks.sh list
#   bash access-networks.sh disable "Dispatch floor"
#   bash access-networks.sh disable-all          (everyone must sign in)
source "$(dirname "$0")/scripts/common.sh"
need_env
if [ $# -eq 0 ]; then sed -n '2,5p' "$0"; exit 0; fi
cli access "$@"
