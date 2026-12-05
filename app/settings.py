"""Read and change database-stored settings. Only values changed from their default are stored."""
from __future__ import annotations

import json
import os
from typing import Any

from app import audit, config, db
from app.settings_schema import BY_KEY, SETTINGS
from app.util import iso


def _stored(readonly: bool = True) -> dict[str, Any]:
    with db.connect("config", readonly=readonly) as conn:
        return {r["key"]: r for r in conn.execute("SELECT key, value, changed_by, changed_at FROM settings")}


def get(key: str) -> Any:
    return all_values()[key]


def all_values() -> dict[str, Any]:
    """Every setting's effective value. A stored value that no longer validates falls back to the default."""
    values = {s.key: s.default for s in SETTINGS}
    for key, row in _stored().items():
        s = BY_KEY.get(key)
        if not s:
            continue
        try:
            raw = json.loads(row["value"])
            values[key] = s.validate(str(raw) if not isinstance(raw, bool) else ("on" if raw else "off"))
        except (ValueError, json.JSONDecodeError):
            pass  # flagged by invalid_stored()
    return values


def invalid_stored() -> list[str]:
    bad = []
    for key, row in _stored().items():
        s = BY_KEY.get(key)
        if not s:
            continue
        try:
            raw = json.loads(row["value"])
            s.validate(str(raw) if not isinstance(raw, bool) else ("on" if raw else "off"))
        except (ValueError, json.JSONDecodeError):
            bad.append(key)
    return bad


def details() -> list[dict]:
    """For the admin page: each setting with value, default flag and who changed it."""
    stored = _stored()
    values = all_values()
    out = []
    for s in SETTINGS:
        row = stored.get(s.key)
        out.append({"s": s, "value": values[s.key], "changed": row is not None,
                    "changed_by": row["changed_by"] if row else None,
                    "changed_at": row["changed_at"] if row else None})
    return out


def change(key: str, raw: str, actor: audit.Actor) -> tuple[Any, Any]:
    """Validate and store. Raises KeyError for unknown keys, ValueError for bad values."""
    s = BY_KEY[key]
    new = s.validate(raw)
    old = get(key)
    if new == old:
        return old, new
    with db.connect("config") as conn:
        if new == s.default:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        else:
            conn.execute(
                "INSERT INTO settings (key, value, changed_by, changed_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value, changed_by = excluded.changed_by,"
                " changed_at = excluded.changed_at",
                (key, json.dumps(new), actor.account_id, iso()),
            )
    audit.record("setting.change", actor, key=key, old=old, new=new)
    publish_snapshot()
    return old, new


def reset(key: str, actor: audit.Actor) -> bool:
    s = BY_KEY[key]
    with db.connect("config") as conn:
        n = conn.execute("DELETE FROM settings WHERE key = ?", (key,)).rowcount
    if n:
        audit.record("setting.reset", actor, key=key, default=s.default)
    publish_snapshot()
    return bool(n)


# ---------- the collector's read-only copy ----------
def publish_snapshot() -> None:
    """Write the settings the collector may read to shared/collector.json (atomic replace).

    The collector never opens the web databases; this file is its only view of configuration.
    Nothing secret is in settings, so the whole set is copied.
    """
    config.SHARED_DIR.mkdir(parents=True, exist_ok=True)
    tmp = config.COLLECTOR_SNAPSHOT.with_suffix(".tmp")
    tmp.write_text(json.dumps({"settings": all_values(), "sources": _sources_for_collector()}, sort_keys=True),
                   encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, config.COLLECTOR_SNAPSHOT)


SOURCE_FIELDS = ("id", "name", "url", "source_type", "mapping", "county", "interval_min", "allow_http", "state")


def _sources_for_collector() -> list[dict]:
    """Every source that isn't retired (paused ones too, so the collector can test them)."""
    try:
        with db.connect("config", readonly=True) as conn:
            rows = conn.execute("SELECT * FROM sources WHERE state != 'retired' ORDER BY id").fetchall()
    except Exception:  # before the sources table exists
        return []
    out = []
    for r in rows:
        d = {k: r[k] for k in SOURCE_FIELDS}
        d["mapping"] = json.loads(d["mapping"] or "{}")
        out.append(d)
    return out


def snapshot_sources() -> list[dict]:
    """For the collector: the sources from the snapshot (empty if it can't be read)."""
    try:
        data = json.loads(config.COLLECTOR_SNAPSHOT.read_text(encoding="utf-8")).get("sources", [])
    except (OSError, ValueError, AttributeError):
        return []
    return [d for d in data if isinstance(d, dict) and all(k in d for k in SOURCE_FIELDS)]


def snapshot_values() -> dict[str, Any]:
    """For the collector: settings from the snapshot, each re-validated; defaults if missing or invalid."""
    values = {s.key: s.default for s in SETTINGS}
    try:
        data = json.loads(config.COLLECTOR_SNAPSHOT.read_text(encoding="utf-8")).get("settings", {})
    except (OSError, ValueError, AttributeError):
        return values
    for key, raw in data.items():
        s = BY_KEY.get(key)
        if not s:
            continue
        try:
            values[key] = s.validate(("on" if raw else "off") if isinstance(raw, bool) else str(raw))
        except ValueError:
            pass
    return values
