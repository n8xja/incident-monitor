#!/usr/bin/env bash
# Installs every fix: gets the latest code, rebuilds with fresh base images, restarts.
source "$(dirname "$0")/scripts/common.sh"
need_env
git pull --ff-only
chmod -R u=rwX,go=rX app proxy scripts *.sh 2>/dev/null || true
compose build --pull
compose up -d
echo "Updated. Compare .env with .env.example for any new lines (updates never edit your .env)."
