"""Offline place lookup: West Virginia towns and county centres bundled in the image.
No address ever leaves the server, so the best precision is a town centre."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"


@lru_cache(maxsize=1)
def counties() -> dict:
    return json.loads((DATA / "counties.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def places() -> dict:
    return json.loads((DATA / "places.json").read_text(encoding="utf-8"))


def norm_town(t: str | None) -> str:
    t = (t or "").upper().strip()
    t = re.sub(r"^(CITY|TOWN|VILLAGE) OF\s+", "", t)
    t = t.replace(".", "")
    t = re.sub(r"^ST\s+", "SAINT ", t)
    return re.sub(r"\s+", " ", t).strip()


def town_display(t: str | None) -> str:
    return norm_town(t).title().replace("Saint ", "St. ")


def county_name(text: str | None) -> str | None:
    """'Wood County' / 'WOOD' / 'Wood' -> 'Wood' if it is a WV county."""
    t = re.sub(r"\s+county$", "", (text or "").strip(), flags=re.I).strip()
    for name in counties():
        if name.lower() == t.lower():
            return name
    return None


def find_place(town: str | None, county: str | None = None) -> dict | None:
    for p in places().get(norm_town(town), []):
        if county is None or p["county"] == county:
            return p
    return None


def county_center(county: str | None):
    c = counties().get(county or "")
    return c["center"] if c else None


@lru_cache(maxsize=1)
def _town_pattern():
    names = sorted((n for n in places() if len(n) >= 4), key=len, reverse=True)
    return re.compile(r"\b(" + "|".join(re.escape(n) for n in names) + r")\b")


def towns_in_text(text: str) -> list[str]:
    """Town names (normalised) mentioned in free text, longest match first."""
    return _town_pattern().findall((text or "").upper())


def counties_in_text(text: str) -> list[str]:
    found = []
    for name in counties():
        if re.search(rf"\b{re.escape(name)}\s+(County|Co\.)", text or "", re.I):
            found.append(name)
    return found


def locate(rec: dict) -> None:
    """Fill lat/lon/precision on a record from its town, counties or county. Never finer than a town."""
    if rec.get("counties") and len(rec["counties"]) > 1:
        pts = [county_center(n) for n in rec["counties"] if county_center(n)]
        if pts:
            rec["lat"] = round(sum(p[0] for p in pts) / len(pts), 4)
            rec["lon"] = round(sum(p[1] for p in pts) / len(pts), 4)
            rec["precision"] = "county"
            return
    p = find_place(rec.get("town"), rec.get("county")) if rec.get("town") else None
    if p:
        rec["lat"], rec["lon"], rec["precision"] = round(p["lat"], 4), round(p["lon"], 4), "town"
        return
    cc = county_center(rec.get("county"))
    if cc:
        rec["lat"], rec["lon"], rec["precision"] = cc[0], cc[1], "county"
    else:
        rec["lat"] = rec["lon"] = None
        rec["precision"] = "none"


def place(town: str | None, county: str | None, counties: list[str] | None = None):
    """(lat, lon, precision) using the bundled lists only. Never finer than a town centre."""
    rec = {"town": town, "county": county, "counties": counties or []}
    locate(rec)
    return rec["lat"], rec["lon"], rec["precision"]
