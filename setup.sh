#!/usr/bin/env bash
# Creates .env and the data folders with safe permissions. Safe to run again; never overwrites .env.
set -euo pipefail
cd "$(dirname "$0")"
SUDO=""; [ "$(id -u)" -ne 0 ] && SUDO="sudo"
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example."
fi
chmod 600 .env
mkdir -p data/web data/incidents data/shared data/flags data/raw certs branding secrets
# The key that signs the audit log. Made once; keep it with your backups of data/.
if [ ! -s secrets/audit_key ]; then
  head -c 48 /dev/urandom | base64 | tr -d '\n' > secrets/audit_key
  echo "Created the audit log signing key in secrets/audit_key."
fi
# The containers run as user 1000, so they must own the folders they write to.
$SUDO chown -R 1000:1000 data certs secrets
$SUDO chmod 700 data data/web data/incidents data/flags data/raw certs secrets
$SUDO chmod 755 data/shared
$SUDO chmod 600 secrets/audit_key
chmod 755 branding
if grep -q '^SERVER_NAME=monitor.example.lan' .env; then
  echo
  echo "Now edit .env and set SERVER_NAME to this server's name, for example:"
  echo "  nano .env"
  echo "Then run: bash start.sh"
else
  echo "Setup done. Next: bash start.sh"
fi
