"""Original pages as fetched, kept only for fixing parsers (setting: Keep original source pages).

They can hold exact addresses and names, so they live in data/raw/raw.db, which is mounted only into the
collector. Admins read them on the server with show-source.sh; no web page shows them.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

from app import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_responses (
    id INTEGER PRIMARY KEY,
    source_id TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    url TEXT NOT NULL,
    content_type TEXT NOT NULL,
    body BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_raw_source ON raw_responses(source_id, id);
"""


def _conn() -> sqlite3.Connection:
    config.RAW_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.RAW_DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    try:
        config.RAW_DB.chmod(0o600)
    except OSError:
        pass
    return conn


def save(source_id: str, fetched_at: str, items: list[tuple[str, str, bytes]]) -> None:
    conn = _conn()
    try:
        conn.executemany("INSERT INTO raw_responses (source_id, fetched_at, url, content_type, body) VALUES (?, ?, ?, ?, ?)",
                         [(source_id, fetched_at, u[:500], c[:100], b) for u, c, b in items])
        conn.commit()
    finally:
        conn.close()


def purge(hours: int) -> None:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
    conn = _conn()
    try:
        conn.execute("DELETE FROM raw_responses WHERE fetched_at < ?", (cutoff,))
        conn.commit()
    finally:
        conn.close()


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="rawstore")
    p.add_argument("source_id")
    p.add_argument("--full", action="store_true")
    a = p.parse_args(argv)
    if not config.RAW_DB.exists():
        print("\nNo original pages kept (none fetched yet, or the setting is 0).")
        return
    conn = _conn()
    row = conn.execute("SELECT * FROM raw_responses WHERE source_id = ? ORDER BY id DESC LIMIT 1", (a.source_id,)).fetchone()
    conn.close()
    if not row:
        print("\nNo original page kept for this source (none fetched yet, or older than the retention setting).")
        return
    body = bytes(row["body"]).decode("utf-8", errors="replace")
    print(f"\nNewest original page kept, fetched {row['fetched_at']} from {row['url']} ({len(body)} characters).")
    print("It is as the source published it and may contain personal details; don't paste it anywhere public.\n")
    sys.stdout.write(body if a.full else body[:3000] + ("\n... (add --full to print it all)\n" if len(body) > 3000 else "\n"))


if __name__ == "__main__":
    main()
