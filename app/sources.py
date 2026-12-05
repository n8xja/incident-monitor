"""Sources: stored in config.db, managed on the admin Sources page, seen by the collector only through the
settings snapshot. Every change is validated, audit-logged, and pauses the source until it passes a new test."""
from __future__ import annotations

import ipaddress
import json
import re
import uuid
from datetime import date, timedelta
from urllib.parse import urlsplit

from app import audit, config, db, settings
from app.fingerprint import source_fingerprint
from app.collector import places
from app.collector.parsers import GENERIC, TYPES
from app.util import iso, now, parse_iso

STATES = ("active", "paused", "retired")
MAPPING_KEYS = {"list_path", "type_field", "time_field", "location_field", "town_field", "county_field"}
TEST_VALID_HOURS = 24

# Built-in sources: the hosted monitor's sources, with the terms checks already done. They arrive paused:
# test each one on the Sources page, then resume it.
BUILT_IN = [
    dict(id="boone911", name="Boone County 911 active calls", url="https://booneema.github.io/CAD/",
         source_type="boone_cad", county="Boone", interval_min=5, terms_url="https://booneema.github.io/CAD/",
         terms_checked_on="2026-10-08", attribution="Boone County 911 / Boone County OEM"),
    dict(id="kanawha911", name="Metro 911 of Kanawha County live traffic calls",
         url="https://www.metro911.org/livecalls-nomaps/", source_type="metro911_live", county="Kanawha", interval_min=5,
         terms_url="https://www.metro911.org/livecalls-nomaps/", terms_checked_on="2026-10-08",
         attribution="Metro 911 of Kanawha County"),
    dict(id="kanawharss", name="Metro 911 of Kanawha County alerts", url="https://metro911.org/rssalerts",
         source_type="rss_alerts", county="Kanawha", interval_min=5, terms_url="https://metro911.org/rssalerts",
         terms_checked_on="2026-10-08", attribution="Metro 911 of Kanawha County"),
    dict(id="wv511", name="WV511 travel delays", url="https://wv511.org/TravelConditions/TravelDelay.aspx",
         source_type="wv511", county="", interval_min=5, terms_url="https://wv511.org/",
         terms_checked_on="2026-10-08", attribution="WV511, West Virginia Division of Highways"),
    dict(id="nws", name="National Weather Service alerts", url="https://api.weather.gov/alerts/active?area=WV",
         source_type="nws_alerts", county="", interval_min=5,
         terms_url="https://www.weather.gov/documentation/services-web-api", terms_checked_on="2026-12-04",
         attribution="National Weather Service"),
    dict(id="nwslsr", name="NWS Local Storm Reports", url="https://api.weather.gov/products/types/LSR",
         source_type="nws_lsr", county="", interval_min=15,
         terms_url="https://www.weather.gov/documentation/services-web-api", terms_checked_on="2026-12-04",
         attribution="National Weather Service", mapping={"offices": ["RLX", "PBZ", "LWX", "RNK"]}),
    dict(id="ipaws", name="FEMA IPAWS emergency alerts (OpenFEMA)",
         url="https://www.fema.gov/api/open/v1/IpawsArchivedAlerts", source_type="openfema_ipaws", county="",
         interval_min=15, terms_url="https://www.fema.gov/about/openfema/terms-conditions",
         terms_checked_on="2026-10-08",
         attribution="FEMA OpenFEMA. This product uses the FEMA OpenFEMA API, but is not endorsed by FEMA."),
    dict(id="metronews", name="WV MetroNews", url="https://wvmetronews.com/feed/", source_type="rss_news", county="",
         interval_min=30, terms_url="https://wvmetronews.com/", terms_checked_on="2026-10-08",
         attribution="WV MetroNews"),
    dict(id="kanawhaso", name="Kanawha County Sheriff's Office press releases",
         url="https://www.kanawhasheriff.us/feed/", source_type="rss_news", county="Kanawha", interval_min=60,
         terms_url="https://www.kanawhasheriff.us/", terms_checked_on="2026-10-10",
         attribution="Kanawha County Sheriff's Office"),
]


def _row_to_dict(r) -> dict:
    d = dict(r)
    d["mapping"] = json.loads(d.get("mapping") or "{}")
    return d


def list_sources(include_retired: bool = False) -> list[dict]:
    with db.connect("config", readonly=True) as conn:
        rows = conn.execute("SELECT * FROM sources ORDER BY state = 'retired', name").fetchall()
    return [_row_to_dict(r) for r in rows if include_retired or r["state"] != "retired"]


def get(source_id: str) -> dict | None:
    with db.connect("config", readonly=True) as conn:
        r = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
    return _row_to_dict(r) if r else None


def seed_built_ins() -> int:
    """Add built-in sources that aren't there yet, paused. Never changes or revives existing ones."""
    added = 0
    with db.connect("config") as conn:
        for b in BUILT_IN:
            if conn.execute("SELECT 1 FROM sources WHERE id = ?", (b["id"],)).fetchone():
                continue
            conn.execute(
                "INSERT INTO sources (id, name, url, source_type, mapping, county, interval_min, terms_url,"
                " terms_checked_on, attribution, state, paused_reason, built_in, changed_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'paused', ?, 1, ?)",
                (b["id"], b["name"], b["url"], b["source_type"], json.dumps(b.get("mapping") or {}), b["county"],
                 b["interval_min"], b["terms_url"], b["terms_checked_on"], b["attribution"],
                 "New built-in source: test it, then resume.", iso()))
            added += 1
    return added


# ---------- validation ----------
def _text(value, label: str, limit: int, required: bool = True) -> str:
    v = (value or "").strip()
    if required and not v:
        raise ValueError(f"{label} is required.")
    if len(v) > limit or re.search(r"[\x00-\x1f\x7f]", v):
        raise ValueError(f"{label} must be {limit} characters or fewer, on one line.")
    return v


def check_url(url: str, allow_http: bool, label: str = "Address") -> str:
    url = _text(url, label, 500)
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or (parts.scheme == "http" and not allow_http):
        raise ValueError(f"{label} must start with https:// (tick 'Allow plain http' only if the source has no https).")
    if not parts.hostname or parts.username or parts.password or any(c in url for c in "\"'<> \\"):
        raise ValueError(f"{label} isn't a valid web address.")
    try:
        ipaddress.ip_address(parts.hostname)
        raise ValueError(f"{label} must use a host name, not an IP address.")
    except ValueError as exc:
        if "host name" in str(exc):
            raise
    host = parts.hostname
    if host.endswith(".") or host in ("localhost",) or host.endswith((".local", ".internal", ".lan", ".home",
                                                                       ".localdomain", ".localhost")):
        raise ValueError(f"{label} points to a local network name; that isn't allowed.")
    try:
        port = parts.port
    except ValueError:
        raise ValueError(f"{label} has an invalid port.") from None
    if port not in (None, 80, 443, 8080, 8443):
        raise ValueError(f"{label} must use a standard web port (80, 443, 8080 or 8443).")
    return url


def check_mapping(source_type: str, raw) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "{}")
        except ValueError:
            raise ValueError("The field mapping isn't valid.") from None
    raw = raw or {}
    if not isinstance(raw, dict):
        raise ValueError("The field mapping isn't valid.")
    out = {}
    if source_type == "nws_lsr":
        offices = [o for o in (raw.get("offices") or []) if isinstance(o, str) and re.fullmatch(r"[A-Z]{3}", o)]
        return {"offices": offices[:8]} if offices else {}
    if source_type not in ("json_mapping", "html_table"):
        return {}
    for k in MAPPING_KEYS:
        v = raw.get(k)
        if v:
            out[k] = _text(str(v), k.replace("_", " "), 100)
    if raw.get("lists_current"):
        out["lists_current"] = True
    if "type_field" not in out:
        raise ValueError("Say which field or column holds the call or event type.")
    if source_type == "json_mapping" and "list_path" not in out:
        out["list_path"] = ""
    return out


def validate(form: dict, existing: dict | None = None) -> dict:
    source_type = (form.get("source_type") or (existing or {}).get("source_type") or "").strip()
    if source_type not in TYPES:
        raise ValueError("Choose a source type from the list.")
    allow_http = bool(form.get("allow_http"))
    county = (form.get("county") or "").strip()
    if county and not places.county_name(county):
        raise ValueError("County must be a West Virginia county name, or blank.")
    try:
        interval = int(form.get("interval_min") or 0)
    except ValueError:
        raise ValueError("Check interval must be a whole number of minutes.") from None
    if not 2 <= interval <= 1440:
        raise ValueError("Check every 2 to 1440 minutes.")
    terms_url = (form.get("terms_url") or "").strip()
    if terms_url:
        check_url(terms_url, False, "Terms page address")
    checked = (form.get("terms_checked_on") or "").strip()
    if checked:
        try:
            d = date.fromisoformat(checked)
        except ValueError:
            raise ValueError("Date terms were checked must look like 2026-12-04.") from None
        if d > now().date():
            raise ValueError("Date terms were checked can't be in the future.")
    return {
        "name": _text(form.get("name"), "Name", 80),
        "url": check_url(form.get("url"), allow_http),
        "source_type": source_type,
        "mapping": check_mapping(source_type, form.get("mapping") if "mapping" in form else _mapping_from_form(form)),
        "county": places.county_name(county) or "",
        "interval_min": interval,
        "allow_http": int(allow_http),
        "terms_url": terms_url,
        "terms_checked_on": checked,
        "attribution": _text(form.get("attribution"), "Attribution", 200, required=False),
    }


def _mapping_from_form(form: dict) -> dict:
    m = {k: form.get("map_" + k, "") for k in MAPPING_KEYS}
    if form.get("map_lists_current"):
        m["lists_current"] = True
    if form.get("map_offices"):
        m["offices"] = [o.strip().upper() for o in form["map_offices"].split(",")]
    return m


def fingerprint(s: dict) -> str:
    """What a test result is tied to: changing any of these needs a new test."""
    return source_fingerprint(s)


def _slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "", name.lower())[:20] or "source"
    existing = {s["id"] for s in list_sources(include_retired=True)}
    sid, n = base, 2
    while sid in existing:
        sid, n = f"{base}{n}", n + 1
    return sid


# ---------- changes (each audit-logged, each re-publishes the collector snapshot) ----------
def add(form: dict, actor: audit.Actor) -> str:
    v = validate(form)
    sid = _slug(v["name"])
    with db.connect("config") as conn:
        conn.execute(
            "INSERT INTO sources (id, name, url, source_type, mapping, county, interval_min, allow_http, terms_url,"
            " terms_checked_on, attribution, state, paused_reason, built_in, changed_by, changed_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'paused', 'New source: test it, then resume.', 0, ?, ?)",
            (sid, v["name"], v["url"], v["source_type"], json.dumps(v["mapping"]), v["county"], v["interval_min"],
             v["allow_http"], v["terms_url"], v["terms_checked_on"], v["attribution"], actor.account_id, iso()))
    audit.record("source.add", actor, source=sid, **{k: v[k] for k in ("name", "url", "source_type", "interval_min")})
    settings.publish_snapshot()
    return sid


def edit(source_id: str, form: dict, actor: audit.Actor) -> bool:
    """Returns True if the change paused the source (address, type, mapping, county or http changed)."""
    old = get(source_id)
    if old is None or old["state"] == "retired":
        raise ValueError("That source doesn't exist or is retired.")
    if old["source_type"] == "nws_lsr" and not form.get("map_offices") and "mapping" not in form:
        form = {**form, "mapping": json.dumps(old["mapping"])}  # the form has no offices field: keep them
    v = validate(form, old)
    retest = fingerprint(v) != fingerprint(old)
    with db.connect("config") as conn:
        conn.execute(
            "UPDATE sources SET name = ?, url = ?, source_type = ?, mapping = ?, county = ?, interval_min = ?,"
            " allow_http = ?, terms_url = ?, terms_checked_on = ?, attribution = ?, changed_by = ?, changed_at = ?"
            + (", state = 'paused', paused_reason = 'Changed: test it, then resume.', last_test_ok_at = NULL" if retest else "")
            + " WHERE id = ?",
            (v["name"], v["url"], v["source_type"], json.dumps(v["mapping"]), v["county"], v["interval_min"],
             v["allow_http"], v["terms_url"], v["terms_checked_on"], v["attribution"], actor.account_id, iso(), source_id))
    changes = {k: {"old": old.get(k), "new": v[k]} for k in v if old.get(k) != v[k]}
    audit.record("source.edit", actor, source=source_id, changes=changes, paused=retest)
    settings.publish_snapshot()
    return retest


def resume_problem(s: dict) -> str | None:
    if s["state"] == "retired":
        return "Retired sources can't be resumed."
    if not s["terms_url"] or not s["terms_checked_on"]:
        return "Record the terms page and the date you checked that automated collection is allowed."
    ok_at = parse_iso(s.get("last_test_ok_at"))
    if not ok_at or now() - ok_at > timedelta(hours=TEST_VALID_HOURS):
        return "Run a test first; resuming needs a test that passed in the last 24 hours."
    return None


def set_state(source_id: str, state: str, reason: str, actor: audit.Actor) -> None:
    s = get(source_id)
    if s is None or state not in STATES:
        raise ValueError("That source doesn't exist.")
    reason = _text(reason, "Reason", 200, required=state == "paused")
    if state == "active":
        problem = resume_problem(s)
        if problem:
            raise ValueError(problem)
    with db.connect("config") as conn:
        conn.execute("UPDATE sources SET state = ?, paused_reason = ?, changed_by = ?, changed_at = ? WHERE id = ?",
                     (state, reason if state != "active" else "", actor.account_id, iso(), source_id))
    audit.record({"active": "source.resume", "paused": "source.pause", "retired": "source.retire"}[state], actor,
                 source=source_id, reason=reason)
    settings.publish_snapshot()


# ---------- tests: the web app can't reach the internet, so the collector runs them ----------
TEST_ID = re.compile(r"^[0-9a-f]{32}$")


def request_test(source_id: str, actor: audit.Actor) -> str:
    """Ask the collector to test a source. The request (and the exact configuration it is for) is recorded in
    config.db, which the collector can't write; the flag file only names the request and the source."""
    s = get(source_id)
    if s is None or s["state"] == "retired":
        raise ValueError("That source doesn't exist or is retired.")
    req = uuid.uuid4().hex
    with db.connect("config") as conn:
        conn.execute("DELETE FROM test_requests WHERE created_at < ?", (iso(now() - timedelta(days=1)),))
        conn.execute("INSERT INTO test_requests (request_id, source_id, fingerprint, created_at) VALUES (?, ?, ?, ?)",
                     (req, source_id, fingerprint(s), iso()))
    settings.publish_snapshot()  # make sure the collector tests the configuration saved right now
    config.FLAG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = config.FLAG_DIR / f"test-{req}.tmp"
    tmp.write_text(json.dumps({"request_id": req, "source": {"id": source_id}}), encoding="utf-8")
    tmp.rename(config.FLAG_DIR / f"test-{req}.json")
    audit.record("source.test", actor, source=source_id)
    return req


def test_result(req: str):
    """(request row from config.db, result row from the collector) for a test request id."""
    if not TEST_ID.match(req or ""):
        return None, None
    with db.connect("config", readonly=True) as conn:
        request = conn.execute("SELECT * FROM test_requests WHERE request_id = ?", (req,)).fetchone()
    if request is None:
        return None, None
    try:
        with db.connect("incidents", readonly=True) as conn:
            row = conn.execute("SELECT * FROM test_results WHERE request_id = ?", (req,)).fetchone()
    except Exception:
        row = None
    return dict(request), row


def record_test_pass(request: dict, row) -> bool:
    """Count a passed test only if the collector tested exactly the configuration that was requested and that
    is still saved now. The time recorded is the web app's own clock, never the collector's."""
    s = get(request["source_id"])
    if s is None or row is None or not row["ok"] or not row["finished_at"]:
        return False
    if not (row["fingerprint"] == request["fingerprint"] == fingerprint(s)):
        return False
    finished, requested = parse_iso(row["finished_at"]), parse_iso(request["created_at"])
    if finished is None or requested is None or finished.tzinfo is None:
        return False
    if not (requested - timedelta(minutes=1) <= finished <= now() + timedelta(minutes=1)):
        return False
    stamp = iso(min(finished, now()))
    with db.connect("config") as conn:
        conn.execute("UPDATE sources SET last_test_ok_at = ? WHERE id = ? AND (last_test_ok_at IS NULL OR last_test_ok_at < ?)",
                     (stamp, s["id"], stamp))
    return True


def health() -> dict:
    """Latest runs per source, for the Coverage page."""
    out = {}
    try:
        with db.connect("incidents", readonly=True) as conn:
            for r in conn.execute("SELECT * FROM source_runs WHERE id IN (SELECT MAX(id) FROM source_runs GROUP BY source_id)"):
                out[r["source_id"]] = dict(r)
            for sid in list(out):
                last3 = [x["ok"] for x in conn.execute(
                    "SELECT ok FROM source_runs WHERE source_id = ? AND finished IS NOT NULL ORDER BY id DESC LIMIT 3", (sid,))]
                ok_row = conn.execute("SELECT MAX(finished) FROM source_runs WHERE source_id = ? AND ok = 1", (sid,)).fetchone()
                out[sid]["failing"] = len(last3) == 3 and not any(last3)
                out[sid]["last_success"] = ok_row[0]
    except Exception:
        pass
    return out
