"""Collector. The only container with internet access.

Every 15 seconds it: records a heartbeat; runs each active source that is due; runs every active source if
"Collect now" was pressed; runs any test the Sources page asked for; closes expired reports; and once an hour
applies the retention settings. Configuration comes only from the read-only snapshot the web app publishes.
"""
from __future__ import annotations

import json
import logging
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app import config, db, settings  # noqa: E402
from app.collector import fetch, pipeline, rawstore  # noqa: E402
from app.collector.parsers import TYPES, URL_BUILDERS, ParseError  # noqa: E402
from app.fingerprint import source_fingerprint  # noqa: E402

log = logging.getLogger("incident-monitor.collector")
LOOP_SECONDS = 15
EXTRA_HOSTS = {"nws_lsr": {"api.weather.gov"}}
EVENT_TYPES = {"rss_news", "rss_alerts", "nws_lsr"}  # reports that close by age rather than by disappearing
RAW_MAX_BYTES = 2 * 1024 * 1024
TEST_FLAG = re.compile(r"^test-([0-9a-f]{32})\.json$")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _meta(key: str, value: str) -> None:
    with db.connect("incidents") as conn:
        conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (key, value))


def heartbeat() -> None:
    _meta("heartbeat", iso(utcnow()))


def allowlists(sources: list[dict]) -> tuple[set[str], set[str]]:
    hosts, http_hosts = set(), set()
    for s in sources:
        host = (urlsplit(s["url"]).hostname or "").lower()
        if host:
            hosts.add(host)
            if s.get("allow_http"):
                http_hosts.add(host)
        hosts |= EXTRA_HOSTS.get(s["source_type"], set())
    return hosts, http_hosts


RUN_BUDGET_FACTOR = 4  # one source's whole run (all its requests) may take at most 4 x the fetch timeout


class Runner:
    def __init__(self, sources: list[dict], values: dict):
        self.values = values
        self.hosts, self.http_hosts = allowlists(sources)
        self.raw: list[tuple[str, str, bytes]] = []
        self.deadline = time.monotonic() + RUN_BUDGET_FACTOR * float(values["fetch_timeout_s"])

    def get(self, url: str) -> str:
        if time.monotonic() >= self.deadline:
            raise fetch.FetchError("This source took too long overall; the rest of this run was skipped.")
        resp = fetch.fetch(url, allowed_hosts=self.hosts, allow_http_hosts=self.http_hosts,
                           contact=self.values["fetch_contact"], max_bytes=self.values["fetch_max_mb"] * 1024 * 1024,
                           timeout=float(self.values["fetch_timeout_s"]), deadline=self.deadline)
        if self.values["raw_retention_hours"] > 0:
            self.raw.append((url, resp.content_type, resp.body[:RAW_MAX_BYTES]))
        return resp.text()

    def parse(self, source: dict, now: datetime):
        source_type = source["source_type"]
        if source_type not in TYPES:
            raise ParseError(f"Unknown source type '{source_type}'.")
        url = URL_BUILDERS[source_type](source, now) if source_type in URL_BUILDERS else source["url"]
        parsed = TYPES[source_type][1](source, self.get(url), now, more=self.get)
        records, rejected, problems = pipeline.prepare(source, parsed)
        return parsed, records, rejected, problems

    def save_raw(self, source_id: str, now: datetime) -> None:
        """Keeping original pages is only an aid for fixing parsers: failing to save one never fails a run."""
        if self.raw:
            try:
                rawstore.save(source_id, iso(now), self.raw)
            except Exception as exc:
                log.warning("couldn't keep the original page for %s (%s); run setup.sh to fix folder permissions",
                            source_id, type(exc).__name__)
        self.raw = []


def safe_error(exc: Exception) -> str:
    """A message safe to show admins: our own errors as written, anything else by type only."""
    if isinstance(exc, (fetch.FetchError, ParseError, ValueError)):
        return str(exc)[:300]
    if isinstance(exc, json.JSONDecodeError):
        return "The answer wasn't valid JSON."
    return f"Unexpected error ({type(exc).__name__}); see the collector log."


def collect(source: dict, values: dict, all_sources: list[dict]) -> None:
    now = utcnow()
    with db.connect("incidents") as conn:
        run_id = conn.execute("INSERT INTO source_runs (source_id, started) VALUES (?, ?)",
                              (source["id"], iso(now))).lastrowid
    runner = Runner(all_sources, values)
    ok, found, new, rejected, error = 0, 0, 0, 0, None
    try:
        parsed, records, rejected, problems = runner.parse(source, now)
        found = parsed.found
        new = pipeline.store(source, records, parsed.lists_current, now)
        ok = 1
        if problems:
            log.info("%s: %d record(s) held back by the privacy rules (%s)", source["id"], rejected,
                     ", ".join(sorted(set(problems))))
    except Exception as exc:  # one source failing never stops the others
        error = safe_error(exc)
        if not isinstance(exc, (fetch.FetchError, ParseError, ValueError)):
            log.exception("%s failed", source["id"])
        else:
            log.warning("%s failed: %s", source["id"], error)
    finally:
        runner.save_raw(source["id"], now)
        with db.connect("incidents") as conn:
            conn.execute("UPDATE source_runs SET finished = ?, ok = ?, rows_found = ?, rows_new = ?, rows_rejected = ?,"
                         " error = ? WHERE id = ?", (iso(utcnow()), ok, found, new, rejected, error, run_id))


def run_test(req: str, values: dict, all_sources: list[dict]) -> None:
    """A test asked for on the Sources page: fetch and parse once, store nothing but the preview."""
    flag = config.FLAG_DIR / f"test-{req}.json"
    now = utcnow()
    try:
        body = json.loads(flag.read_text(encoding="utf-8"))
        flag.unlink()
    except (OSError, ValueError):
        return
    with db.connect("incidents") as conn:
        conn.execute("INSERT OR IGNORE INTO test_results (request_id, created_at) VALUES (?, ?)", (req, iso(now)))
    source = next((s for s in all_sources if s["id"] == (body.get("source") or {}).get("id")), None)
    ok, error, found, rejected, preview = 0, None, 0, 0, []
    runner = Runner(all_sources, values)
    try:
        if source is None:
            raise ValueError("That source isn't in the collector's settings yet. Try again in a minute.")
        if not values["fetch_contact"]:
            raise ValueError("Set the contact email (Settings > Collection) before testing.")
        parsed, records, rejected, problems = runner.parse(source, now)
        found, preview, ok = parsed.found, pipeline.preview_rows(records), 1
        if problems:
            error = f"{rejected} item(s) held back by the privacy rules: {', '.join(sorted(set(problems)))}."
    except Exception as exc:
        error = safe_error(exc)
        if not isinstance(exc, (fetch.FetchError, ParseError, ValueError)):
            log.exception("test of %s failed", (source or {}).get("id"))
    finally:
        if source is not None:
            runner.save_raw(source["id"], now)
        tested = source_fingerprint(source) if source is not None else ""
        with db.connect("incidents") as conn:
            conn.execute("UPDATE test_results SET finished_at = ?, ok = ?, error = ?, found = ?, rejected = ?, preview = ?,"
                         " fingerprint = ? WHERE request_id = ?",
                         (iso(utcnow()), ok, error, found, rejected, json.dumps(preview), tested, req))


def take_flag(name: str) -> bool:
    try:
        (config.FLAG_DIR / name).unlink()
        return True
    except FileNotFoundError:
        return False


def tidy_flags() -> None:
    """Remove test bookkeeping files older than a day."""
    cutoff = time.time() - 86400
    for p in config.FLAG_DIR.glob("test-*"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
        except OSError:
            pass


def loop_once(state: dict) -> None:
    now_ts = time.time()
    values = settings.snapshot_values()
    sources = settings.snapshot_sources()
    heartbeat()
    for p in sorted(config.FLAG_DIR.glob("test-*.json")):
        m = TEST_FLAG.match(p.name)
        if m:
            run_test(m.group(1), values, sources)
    if not values["fetch_contact"]:
        if state.get("blocked") != "contact":
            log.warning("collection is waiting: set the contact email on Admin > Settings > Collection")
            _meta("blocked", "Collection is waiting for the contact email (Admin > Settings > Collection).")
            state["blocked"] = "contact"
        return
    if state.pop("blocked", None):
        _meta("blocked", "")
    collect_all = take_flag("collect-now")
    due = state.setdefault("next_due", {})
    for s in sources:
        if s["state"] != "active":
            continue
        if collect_all or now_ts >= due.get(s["id"], 0):
            collect(s, values, sources)
            due[s["id"]] = time.time() + max(2, int(s["interval_min"])) * 60
            time.sleep(1)  # be polite between sources
    pipeline.sweep(utcnow(), {s["id"] for s in sources if s["source_type"] in EVENT_TYPES})
    if now_ts - state.get("last_purge", 0) > 3600:
        pipeline.purge(values["incident_retention_days"], values["source_run_retention_days"],
                       values["raw_retention_hours"], utcnow())
        purge_error = ""
        try:
            rawstore.purge(values["raw_retention_hours"])
        except Exception as exc:
            log.warning("couldn't tidy kept original pages (%s); run setup.sh to fix folder permissions",
                        type(exc).__name__)
            purge_error = iso(utcnow())
        try:
            _meta("raw_purge_error", purge_error)  # shown on the admin Setup checklist
        except Exception as exc:
            log.warning("couldn't record the tidy-up result (%s)", type(exc).__name__)
        tidy_flags()
        state["last_purge"] = now_ts


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s collector %(levelname)s %(message)s")
    db.init_incidents_database()
    config.FLAG_DIR.mkdir(parents=True, exist_ok=True)
    for _ in range(12):
        if config.COLLECTOR_SNAPSHOT.exists():
            break
        log.info("waiting for the web app to publish settings")
        time.sleep(5)
    log.info("collector started")
    state: dict = {}
    while True:
        try:
            loop_once(state)
        except Exception:
            log.exception("collector loop error")
        time.sleep(LOOP_SECONDS)


if __name__ == "__main__":
    main()
