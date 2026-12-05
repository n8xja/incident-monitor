#!/usr/bin/env bash
# Opens this tool's ports in firewalld (Rocky) or ufw (Ubuntu).
# Important: Docker publishes ports through its own firewall rules, so a port can be reachable even when
# firewalld or ufw says it's closed. To limit who can reach it, set LISTEN_ADDRESS in .env and see
# "Limiting who can reach the server" in INSTALL.md.
#   sudo bash open-firewall.sh               opens HTTPS_PORT (and HTTP_PORT if set) from .env
#   sudo bash open-firewall.sh --close 10443 closes one port
set -euo pipefail
cd "$(dirname "$0")"
if [ "$(id -u)" -ne 0 ]; then echo "Please run with sudo."; exit 1; fi
fw_open()  { if command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1; then firewall-cmd --permanent --add-port="$1/tcp" && firewall-cmd --reload;
             elif command -v ufw >/dev/null; then ufw allow "$1/tcp"; else echo "No firewalld or ufw found."; exit 1; fi; }
fw_close() { if command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1; then firewall-cmd --permanent --remove-port="$1/tcp" && firewall-cmd --reload;
             elif command -v ufw >/dev/null; then ufw delete allow "$1/tcp"; else echo "No firewalld or ufw found."; exit 1; fi; }
if [ "${1:-}" = "--close" ]; then
  [[ "${2:-}" =~ ^[0-9]+$ ]] || { echo "Usage: sudo bash open-firewall.sh --close PORT"; exit 1; }
  fw_close "$2"; echo "Closed $2/tcp in the host firewall. Note: Docker's own rules still publish ports while the containers run (see INSTALL.md)."; exit 0
fi
[ -f .env ] || { echo "No .env yet. Run: bash setup.sh"; exit 1; }
HTTPS_PORT=$(grep -E '^HTTPS_PORT=' .env | cut -d= -f2 || true); HTTPS_PORT=${HTTPS_PORT:-10443}
HTTP_PORT=$(grep -E '^HTTP_PORT=' .env | cut -d= -f2 || true)
[[ "$HTTPS_PORT" =~ ^[0-9]+$ ]] || { echo "HTTPS_PORT in .env isn't a number."; exit 1; }
fw_open "$HTTPS_PORT"; echo "Opened $HTTPS_PORT/tcp."
if [[ "$HTTP_PORT" =~ ^[0-9]+$ ]]; then fw_open "$HTTP_PORT"; echo "Opened $HTTP_PORT/tcp."; fi
