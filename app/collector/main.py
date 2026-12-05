"""Collector. The only container with internet access.

This release only proves the container runs: it records a heartbeat, honours "Collect now" and
applies retention. Sources and the privacy pipeline arrive in the next release.
"""
from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app import config, db, settings  # noqa: E402
from app.util import ago, iso  # noqa: E402

log = logging.getLogger("incident-monitor.collector")
LOOP_SECONDS = 30


def heartbeat() -> None:
    with db.connect("incidents") as conn:
        conn.execute("INSERT INTO meta (key, value) VALUES ('heartbeat', ?)"
                     " ON CONFLICT(key) DO UPDATE SET value = excluded.value", (iso(),))


def purge() -> None:
    s = settings.snapshot_values()
    with db.connect("incidents") as conn:
        conn.execute("DELETE FROM incidents WHERE last_seen < ?", (ago(days=s["incident_retention_days"]),))
        conn.execute("DELETE FROM source_runs WHERE started < ?", (ago(days=s["source_run_retention_days"]),))


def take_collect_flag() -> bool:
    flag = config.FLAG_DIR / "collect-now"
    try:
        flag.unlink()
        return True
    except FileNotFoundError:
        return False


def wait_for_config() -> None:
    """The web app publishes the settings snapshot at start; wait for it (defaults are used meanwhile)."""
    for _ in range(12):
        if config.COLLECTOR_SNAPSHOT.exists():
            return
        log.info("waiting for the web app to publish settings")
        time.sleep(5)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s collector %(levelname)s %(message)s")
    db.init_incidents_database()
    wait_for_config()
    last_purge = 0.0
    log.info("collector started; no sources are configured in this release")
    while True:
        try:
            heartbeat()
            if take_collect_flag():
                log.info("collect-now requested; nothing to collect yet")
            if time.time() - last_purge > 3600:
                purge()
                last_purge = time.time()
        except Exception:
            log.exception("collector loop error")
        time.sleep(LOOP_SECONDS)


if __name__ == "__main__":
    main()
