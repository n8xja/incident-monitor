"""Read-only queries on incidents.db for the web app (the collector is the only writer)."""
from __future__ import annotations

import json
from datetime import timedelta

from app import db
from app.collector import places
from app.collector.classify import TYPE_LABEL, TYPES
from app.util import iso, now

WINDOWS = {"1": 1, "3": 3, "12": 12, "24": 24, "168": 168}


def _conn():
    return db.connect("incidents", readonly=True)


def feed(hours: int = 24, county: str = "", type_: str = "", min_priority: int = 1, limit: int = 500) -> list[dict]:
    sql = ("SELECT * FROM incidents WHERE (time_reported >= ? OR status = 'active') AND priority >= ?")
    args: list = [iso(now() - timedelta(hours=hours)), int(min_priority)]
    if county:
        sql += " AND county = ?"
        args.append(county)
    if type_ in TYPES:
        sql += " AND type = ?"
        args.append(type_)
    sql += " ORDER BY status = 'active' DESC, time_reported DESC LIMIT ?"
    args.append(int(limit))
    try:
        with _conn() as conn:
            rows = [dict(r) for r in conn.execute(sql, args)]
            for r in rows:
                r["sources"] = [x["source_id"] for x in conn.execute(
                    "SELECT DISTINCT source_id FROM reports WHERE incident_id = ?", (r["id"],))]
                r["type_label"] = TYPE_LABEL.get(r["type"], r["type"])
            return rows
    except Exception:
        return []


def incident(incident_id: int) -> tuple[dict | None, list[dict]]:
    try:
        with _conn() as conn:
            inc = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
            if not inc:
                return None, []
            reps = [dict(r) for r in conn.execute(
                "SELECT * FROM reports WHERE incident_id = ? ORDER BY rank, time_reported", (incident_id,))]
        d = dict(inc)
        d["type_label"] = TYPE_LABEL.get(d["type"], d["type"])
        d["counties_list"] = json.loads(d.get("counties") or "[]")
        return d, reps
    except Exception:
        return None, []


def meta() -> dict:
    try:
        with _conn() as conn:
            return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta")}
    except Exception:
        return {}


def recent_runs(source_id: str, limit: int = 10) -> list[dict]:
    try:
        with _conn() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM source_runs WHERE source_id = ? ORDER BY id DESC LIMIT ?", (source_id, int(limit)))]
    except Exception:
        return []


def newest_success() -> str | None:
    try:
        with _conn() as conn:
            return conn.execute("SELECT MAX(finished) FROM source_runs WHERE ok = 1").fetchone()[0]
    except Exception:
        return None


MAP_FIELDS = ("id", "type", "priority", "status", "summary", "location_text", "town", "county", "precision",
              "lat", "lon", "time_reported", "last_seen", "closed_at")


def map_data(include_links: bool, hours: int = 168) -> tuple[list[dict], bool]:
    """Incidents for the map: everything active plus anything reported in the last `hours`. Item links are
    included only for signed-in users (a news link can carry headline words)."""
    since = iso(now() - timedelta(hours=hours))
    try:
        with _conn() as conn:
            rows = conn.execute("SELECT * FROM incidents WHERE time_reported >= ? OR status = 'active'"
                                " ORDER BY status = 'active' DESC, time_reported DESC LIMIT 3000", (since,)).fetchall()
            reps: dict[int, list] = {}
            ids = [r["id"] for r in rows]
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                q = ",".join("?" * len(chunk))
                for r in conn.execute(f"SELECT incident_id, id, source_id, link, sensitive, time_reported, rank"
                                      f" FROM reports WHERE incident_id IN ({q}) ORDER BY rank, time_reported", chunk):
                    reps.setdefault(r["incident_id"], []).append(r)
    except Exception:
        return [], False
    out = []
    for r in rows:
        d = {k: r[k] for k in MAP_FIELDS}
        d["counties"] = json.loads(r["counties"] or "[]")
        d["type_label"] = TYPE_LABEL.get(r["type"], r["type"])
        rs = reps.get(r["id"], [])
        d["sensitive"] = any(x["sensitive"] for x in rs)
        if d["sensitive"] or d["type"] == "medical":
            # never send a street for these, even if a merged report had one; place at the town or county centre
            d["location_text"] = ""
            lat, lon, prec = places.place(r["town"], r["county"])
            d["lat"], d["lon"], d["precision"] = lat, lon, prec
        d["reports"] = [{"source_id": x["source_id"], "time_reported": x["time_reported"],
                         "link": x["link"] if include_links and x["link"] else ""} for x in rs]
        out.append(d)
    return out, True
