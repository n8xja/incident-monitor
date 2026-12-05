"""Turn parsed records into stored incidents: place, privacy-scan, store reports, merge duplicates, close stale ones.

Each source's row is a "report". Reports that describe the same event (from one or several sources) are grouped
into one "incident"; the incident shows its best report (911 centres first, news last).
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timedelta, timezone

from app import db
from app.collector import places, privacy
from app.collector.parsers import ET, Parsed

log = logging.getLogger("incident-monitor.collector")

RANK = {"boone_cad": 0, "metro911_live": 0, "html_table": 0, "json_mapping": 0, "rss_alerts": 1, "openfema_ipaws": 1,
        "wv511": 2, "nws_alerts": 2, "nws_lsr": 2, "rss_news": 4}
GROUP = {"crash": "road", "closure": "road", "other": "road", "violent": "police", "police": "police",
         "fire": "fire", "hazmat": "fire", "medical": "med", "weather": "wx", "missing": "missing"}
STREET_STOP = {"block", "of", "near", "st", "ave", "rd", "dr", "ln", "blvd", "way", "ct", "n", "s", "e", "w", "ne", "nw",
               "se", "sw", "mile", "and", "the", "at", "on", "in", "us", "wv", "cr", "eastbound", "westbound",
               "northbound", "southbound", "ramp", "exit", "lane", "lanes"}
NEWS_HOURS = 6


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds") if dt else None


def parse_iso(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


def report_id(source_id: str, key: str) -> str:
    return f"{source_id}-{hashlib.sha1(key.encode()).hexdigest()[:12]}"


def prepare(source: dict, parsed: Parsed) -> tuple[list[dict], int, list[str]]:
    """Place each record and run the privacy scan. Returns (clean records, rejected count, problem kinds)."""
    ok, rejected, problems = [], 0, []
    for r in parsed.records:
        r = dict(r)
        if r["type"] == "medical" or r.get("sensitive"):
            r["location_text"], r["loc_kind"] = "", "town"
        r["town"] = places.norm_town(r.get("town"))
        county = places.county_name(r.get("county"))
        if not county:
            rejected += 1
            problems.append("no-wv-county")
            continue
        r["county"] = county
        # A town is kept only if it's on the built-in place list: a "town" cell could hold anything, even a name.
        if r["town"] and not places.find_place(r["town"], county):
            r["town"] = ""
        r["lat"], r["lon"], r["precision"] = places.place(r["town"], county, r.get("counties"))
        issues = privacy.scan({**r, "town": places.town_display(r["town"])})
        if issues:
            rejected += 1
            problems.extend(issues)
            continue
        ok.append(r)
    return ok, rejected, problems


def _tokens(loc: str) -> set[str]:
    t = re.sub(r"\d+ block of ", "", (loc or "").lower())
    return set(re.findall(r"[a-z]{3,}|i-\d+|\d+", t)) - STREET_STOP


def is_dup(a: dict, b: dict) -> bool:
    """Ported from the hosted monitor: same county, same kind of event, close in time and place."""
    if a["county"] != b["county"]:
        return False
    ta, tb = parse_iso(a["time_reported"]), parse_iso(b["time_reported"])
    if a["source_id"] == b["source_id"]:
        return (a["type"] == b["type"] and abs(ta - tb) <= timedelta(minutes=5)
                and len(_tokens(a["location_text"]) & _tokens(b["location_text"])) >= 2 and a["town"] == b["town"])
    if GROUP.get(a["type"]) != GROUP.get(b["type"]):
        return False
    news = a["rank"] >= 4 or b["rank"] >= 4
    if abs(ta - tb) > (timedelta(hours=18) if news else timedelta(hours=2)):
        return False
    sa, sb = _tokens(a["location_text"]), _tokens(b["location_text"])
    towns_ok = not a["town"] or not b["town"] or a["town"] == b["town"]
    if sa and sb and towns_ok and len(sa & sb) >= (2 if min(len(sa), len(sb)) >= 2 else 1):
        return True
    return news and bool(a["town"]) and a["town"] == b["town"] and a["type"] == b["type"]


def _refresh_incident(conn, incident_id: int, now: datetime) -> None:
    reps = conn.execute("SELECT * FROM reports WHERE incident_id = ? ORDER BY rank, priority DESC, time_reported",
                        (incident_id,)).fetchall()
    if not reps:
        conn.execute("DELETE FROM incidents WHERE id = ?", (incident_id,))
        return
    best = reps[0]
    active = any(r["status"] == "active" for r in reps)
    closed_at = None if active else max((r["closed_at"] or r["last_seen"]) for r in reps)
    conn.execute(
        "UPDATE incidents SET type = ?, priority = ?, status = ?, summary = ?, location_text = ?, town = ?, county = ?,"
        " counties = ?, precision = ?, lat = ?, lon = ?, time_reported = ?, first_seen = ?, last_seen = ?, closed_at = ?,"
        " expires = ?, primary_report = ?, updated_at = ? WHERE id = ?",
        (best["type"], max(r["priority"] for r in reps), "active" if active else "closed", best["summary"],
         best["location_text"], best["town"], best["county"], best["counties"], best["precision"], best["lat"],
         best["lon"], min(r["time_reported"] for r in reps), min(r["first_seen"] for r in reps),
         max(r["last_seen"] for r in reps), closed_at, best["expires"], best["id"], iso(now), incident_id))


def store(source: dict, records: list[dict], lists_current: bool, now: datetime) -> int:
    """Insert or update this run's reports. Returns how many were new."""
    sid = source["id"]
    rank = RANK.get(source["source_type"], 3)
    new = 0
    seen = set()
    touched: set[int] = set()
    with db.connect("incidents") as conn:
        conn.execute("BEGIN IMMEDIATE")
        for r in records:
            rid = report_id(sid, r["key"])
            if rid in seen:
                continue
            seen.add(rid)
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (rid,)).fetchone()
            fields = dict(type=r["type"], priority=int(r["priority"]), sensitive=int(bool(r.get("sensitive"))),
                          summary=r["summary"][:400], location_text=r["location_text"][:200],
                          town=places.town_display(r["town"]), county=r["county"],
                          counties=json.dumps(r.get("counties") or []), precision=r["precision"], lat=r["lat"],
                          lon=r["lon"], expires=iso(r.get("expires")), link=r.get("link") or "")
            status = r.get("status") or "active"
            if row:
                closed_at = row["closed_at"] if status == "closed" and row["status"] == "closed" else (
                    iso(now) if status == "closed" else None)
                conn.execute(
                    "UPDATE reports SET type=:type, priority=:priority, sensitive=:sensitive, summary=:summary,"
                    " location_text=:location_text, town=:town, county=:county, counties=:counties, precision=:precision,"
                    " lat=:lat, lon=:lon, expires=:expires, link=:link, status=:status, closed_at=:closed_at,"
                    " last_seen=:last_seen WHERE id=:id",
                    {**fields, "status": status, "closed_at": closed_at, "last_seen": iso(now), "id": rid})
                touched.add(row["incident_id"])
                continue
            new += 1
            rep = {**fields, "id": rid, "source_id": sid, "status": status, "time_reported": iso(r["reported"]),
                   "first_seen": iso(now), "last_seen": iso(now), "closed_at": iso(now) if status == "closed" else None,
                   "rank": rank}
            # find an incident this report belongs to: compare with each recent incident's reports
            match = None
            window = (r["reported"] - timedelta(hours=18)).astimezone(timezone.utc)
            for cand in conn.execute("SELECT * FROM reports WHERE county = ? AND time_reported > ? ORDER BY time_reported DESC"
                                     " LIMIT 400", (rep["county"], iso(window))):
                if is_dup(dict(cand), rep):
                    match = cand["incident_id"]
                    break
            if match is None:
                cur = conn.execute(
                    "INSERT INTO incidents (type, priority, status, summary, precision, time_reported, first_seen, last_seen,"
                    " primary_report, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (rep["type"], rep["priority"], status, rep["summary"], rep["precision"], rep["time_reported"],
                     rep["first_seen"], rep["last_seen"], rid, iso(now)))
                match = cur.lastrowid
            rep["incident_id"] = match
            cols = ", ".join(rep)
            conn.execute(f"INSERT INTO reports ({cols}) VALUES ({', '.join(':' + k for k in rep)})", rep)
            touched.add(match)
        # a page that lists only what's open: anything of this source not listed now has closed
        if lists_current:
            for row in conn.execute("SELECT id, incident_id FROM reports WHERE source_id = ? AND status = 'active'", (sid,)).fetchall():
                if row["id"] not in seen:
                    conn.execute("UPDATE reports SET status = 'closed', closed_at = ? WHERE id = ?", (iso(now), row["id"]))
                    touched.add(row["incident_id"])
        for incident_id in touched:
            _refresh_incident(conn, incident_id, now)
    return new


def sweep(now: datetime, event_sources: set[str]) -> None:
    """Close alerts past their expiry, and reports from event-style sources (news, alert feeds, storm reports)
    once they are 6 hours old. Sources that list what's open now are closed by store() instead."""
    with db.connect("incidents") as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute("SELECT id, incident_id, source_id, expires, time_reported FROM reports WHERE status = 'active'").fetchall()
        stale = [r for r in rows
                 if (r["expires"] and r["expires"] < iso(now))
                 or (not r["expires"] and r["source_id"] in event_sources
                     and r["time_reported"] < iso(now - timedelta(hours=NEWS_HOURS)))]
        for r in stale:
            conn.execute("UPDATE reports SET status = 'closed', closed_at = ? WHERE id = ?", (iso(now), r["id"]))
        for incident_id in {r["incident_id"] for r in stale}:
            _refresh_incident(conn, incident_id, now)


def purge(incident_days: int, run_days: int, raw_hours: int, now: datetime) -> None:
    with db.connect("incidents") as conn:
        cutoff = iso(now - timedelta(days=incident_days))
        old = [r["id"] for r in conn.execute("SELECT id FROM incidents WHERE last_seen < ?", (cutoff,))]
        for i in old:
            conn.execute("DELETE FROM reports WHERE incident_id = ?", (i,))
            conn.execute("DELETE FROM incidents WHERE id = ?", (i,))
        conn.execute("DELETE FROM source_runs WHERE started < ?", (iso(now - timedelta(days=run_days)),))
        conn.execute("DELETE FROM test_results WHERE created_at < ?", (iso(now - timedelta(days=1)),))


def preview_rows(records: list[dict]) -> list[dict]:
    """What a test shows: exactly what the feed would display."""
    out = []
    for r in records[:20]:
        out.append({"time": r["reported"].astimezone(ET).strftime("%b %-d %-I:%M %p"), "type": r["type"],
                    "priority": r["priority"], "status": r.get("status") or "active",
                    "place": places.town_display(r["town"]) or "", "county": r["county"], "precision": r["precision"],
                    "location": r["location_text"], "summary": r["summary"]})
    return out
