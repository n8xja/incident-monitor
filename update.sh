#!/usr/bin/env bash
# Installs every fix: gets the latest code, rebuilds with fresh base images, restarts.
source "$(dirname "$0")/scripts/common.sh"
need_env
git pull --ff-only
chmod -R u=rwX,go=rX app proxy scripts *.sh 2>/dev/null || true
# Folders added by newer releases, owned by the containers' user (1000).
SUDO=""; [ "$(id -u)" -ne 0 ] && SUDO="sudo"
for d in data/web data/incidents data/shared data/flags data/raw; do
  if [ ! -d "$d" ]; then $SUDO mkdir -p "$d" && $SUDO chown 1000:1000 "$d" && $SUDO chmod 700 "$d"; fi
done
$SUDO chmod 755 data/shared
compose build --pull
compose up -d
echo "Updated. Compare .env with .env.example for any new lines (updates never edit your .env)."
