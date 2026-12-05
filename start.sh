#!/usr/bin/env bash
# Builds and starts everything, then prints the web address.
source "$(dirname "$0")/scripts/common.sh"
need_env
compose up -d --build
# Read values without running .env as shell code.
NAME=$(grep -E '^SERVER_NAME=' .env | tail -1 | cut -d= -f2- || true)
PORT=$(grep -E '^HTTPS_PORT=' .env | tail -1 | cut -d= -f2- || true); PORT=${PORT:-10443}
echo
echo "Started. Open: https://${NAME}$([ "$PORT" = 443 ] || echo ":$PORT")"
echo "The first time, your browser warns about the self-signed certificate; see INSTALL.md."
if ! cli user list 2>/dev/null | grep -q 'roles='; then
  echo "No users yet. Add the first admin: bash add-user.sh add YOURNAME --role admin"
fi
