"""SQLite access. Every query in the app goes through these helpers with ? parameters only.

Three files keep duties apart:
  web/config.db        settings, guest networks, sources  (web and CLI only)
  web/accounts.db      accounts, MFA, sessions, audit log (web and CLI only)
  incidents/incidents.db  incidents and source runs       (collector writes, web reads)
The collector never sees web/; it gets settings from a read-only JSON snapshot (app/settings.py).
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from app import config

CONFIG_SCHEMA = [
    # version 1
    """
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        changed_by INTEGER,
        changed_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS anon_networks (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        cidr TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1,
        note TEXT NOT NULL DEFAULT '',
        public_confirmed INTEGER NOT NULL DEFAULT 0,
        created_by INTEGER,
        created_at TEXT NOT NULL,
        changed_by INTEGER,
        changed_at TEXT NOT NULL
    );
    """,
]

ACCOUNTS_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS accounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        email TEXT NOT NULL DEFAULT '',
        display_name TEXT NOT NULL DEFAULT '',
        password_hash TEXT,
        disabled INTEGER NOT NULL DEFAULT 0,
        external_issuer TEXT,
        external_subject TEXT,
        failed_count INTEGER NOT NULL DEFAULT 0,
        locked_until TEXT,
        created_at TEXT NOT NULL,
        UNIQUE (external_issuer, external_subject)
    );
    CREATE TABLE IF NOT EXISTS roles (
        account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        role TEXT NOT NULL,
        PRIMARY KEY (account_id, role)
    );
    CREATE TABLE IF NOT EXISTS mfa (
        account_id INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
        method TEXT NOT NULL,
        secret TEXT NOT NULL,
        last_step INTEGER NOT NULL DEFAULT 0,
        recovery_hashes TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        account_id INTEGER REFERENCES accounts(id) ON DELETE CASCADE,
        stage TEXT NOT NULL,
        csrf TEXT NOT NULL,
        method TEXT NOT NULL,
        mfa INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        last_seen TEXT NOT NULL,
        pending_secret TEXT
    );
    CREATE TABLE IF NOT EXISTS sign_in_attempts (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        username TEXT NOT NULL,
        ip TEXT NOT NULL,
        result TEXT NOT NULL,
        method TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS ix_attempts_ip ON sign_in_attempts(ip, at);
    CREATE TABLE IF NOT EXISTS audit_log (
        seq INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        account_id INTEGER,
        actor TEXT NOT NULL,
        method TEXT NOT NULL,
        ip TEXT NOT NULL,
        action TEXT NOT NULL,
        details TEXT NOT NULL,
        prev_hash TEXT NOT NULL,
        hash TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS audit_anchor (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        last_purged_seq INTEGER NOT NULL,
        last_purged_hash TEXT NOT NULL
    );
    """,
]

INCIDENTS_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS incidents (
        id INTEGER PRIMARY KEY,
        type TEXT NOT NULL,
        priority INTEGER NOT NULL,
        summary TEXT NOT NULL,
        location_text TEXT NOT NULL DEFAULT '',
        town TEXT NOT NULL DEFAULT '',
        county TEXT NOT NULL DEFAULT '',
        precision TEXT NOT NULL,
        lat REAL,
        lon REAL,
        time_reported TEXT NOT NULL,
        first_seen TEXT NOT NULL,
        last_seen TEXT NOT NULL,
        primary_report_id INTEGER
    );
    CREATE TABLE IF NOT EXISTS source_runs (
        id INTEGER PRIMARY KEY,
        source_id TEXT NOT NULL,
        started TEXT NOT NULL,
        finished TEXT,
        ok INTEGER NOT NULL DEFAULT 0,
        rows_found INTEGER NOT NULL DEFAULT 0,
        rows_new INTEGER NOT NULL DEFAULT 0,
        rows_rejected INTEGER NOT NULL DEFAULT 0,
        error TEXT
    );
    """,
]


def _connect(path: Path, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    else:
        conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def _migrate(path: Path, steps: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = _connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for i, script in enumerate(steps[version:], start=version + 1):
            conn.executescript(script)
            conn.execute(f"PRAGMA user_version = {int(i)}")
        conn.commit()
    finally:
        conn.close()
    try:
        path.chmod(0o600)
    except OSError:
        pass


def init_web_databases() -> None:
    """Called by the web app and the CLI: they own config.db and accounts.db."""
    _migrate(config.CONFIG_DB, CONFIG_SCHEMA)
    _migrate(config.ACCOUNTS_DB, ACCOUNTS_SCHEMA)


def init_incidents_database() -> None:
    """Called by the collector: it owns incidents.db."""
    _migrate(config.INCIDENTS_DB, INCIDENTS_SCHEMA)


@contextmanager
def connect(name: str, readonly: bool = False) -> Iterator[sqlite3.Connection]:
    path = {"config": config.CONFIG_DB, "accounts": config.ACCOUNTS_DB, "incidents": config.INCIDENTS_DB}[name]
    conn = _connect(path, readonly=readonly)
    try:
        yield conn
        if not readonly:
            conn.commit()
    except Exception:
        if not readonly:
            conn.rollback()
        raise
    finally:
        conn.close()
