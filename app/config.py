"""Bootstrap settings: the few values read from the environment before the database exists.

Everything else lives in the database (see app/settings_schema.py). Keep this list short.
"""
from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "incident-monitor"
VERSION = "0.1.0"

# Where the persistent files live inside the containers. Overridable for tests only.
DATA_DIR = Path(os.environ.get("IM_DATA_DIR", "/srv/data"))
BRANDING_DIR = Path(os.environ.get("IM_BRANDING_DIR", "/srv/branding"))
# Each container sees only the folders it needs (see compose.yaml):
#   web/        config.db, accounts.db   web app and CLI only; never mounted in the collector
#   incidents/  incidents.db             collector writes, web reads
#   shared/     collector.json           web writes a settings snapshot, collector reads it (read-only mount)
#   flags/      collect-now              web drops, collector removes
#   raw/        raw.db                   original pages, collector only (show-source.sh reads it)
WEB_DIR = DATA_DIR / "web"
INCIDENTS_DIR = DATA_DIR / "incidents"
SHARED_DIR = DATA_DIR / "shared"
FLAG_DIR = DATA_DIR / "flags"

CONFIG_DB = WEB_DIR / "config.db"
ACCOUNTS_DB = WEB_DIR / "accounts.db"
INCIDENTS_DB = INCIDENTS_DIR / "incidents.db"
COLLECTOR_SNAPSHOT = SHARED_DIR / "collector.json"
RAW_DB = DATA_DIR / "raw" / "raw.db"  # collector only

# Key that signs audit log entries. Kept outside data/ as a Docker secret, readable by web and CLI only.
AUDIT_KEY_FILE = Path(os.environ.get("IM_AUDIT_KEY_FILE", "/run/secrets/audit_key"))

# Read from .env by Docker Compose. Only used for display and redirects.
SERVER_NAME = os.environ.get("SERVER_NAME", "localhost").strip() or "localhost"
HTTPS_PORT = os.environ.get("HTTPS_PORT", "10443").strip() or "10443"


def external_base_url() -> str:
    """The address people type in their browser, e.g. https://monitor.example.lan:10443"""
    port = "" if HTTPS_PORT == "443" else f":{HTTPS_PORT}"
    return f"https://{SERVER_NAME}{port}"
