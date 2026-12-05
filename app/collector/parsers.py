"""Source types. Each parser turns one fetched page into candidate records.

A parser never stores anything: the pipeline (app/collector/pipeline.py) scrubs, places, scans and merges.
A page the parser can't recognise raises ParseError, so a layout change shows up as a failed run on the
Coverage page instead of silently producing nothing.

Record fields: key, type, priority, sensitive, reported (aware datetime), status ("active"/"closed"),
summary, location_text, loc_kind, town, county, counties (list), expires (aware datetime or None), link.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

import defusedxml.ElementTree as SafeET

from app.collector import classify, places, privacy
from app.collector.htmltables import find_columns, lines, tables

ET = ZoneInfo("America/New_York")
MAX_RECORDS = 500


class ParseError(Exception):
    pass


@dataclass
class Parsed:
    records: list[dict] = field(default_factory=list)
    found: int = 0               # rows/items the page held, before filtering
    lists_current: bool = False  # True if the page lists only what is open now (absent = closed)


def parse_local(s: str) -> datetime:
    """A local (Eastern) or zoned time in the formats these sources use -> aware datetime."""
    s = re.sub(r"\s+", " ", (s or "").strip())
    for fmt in ("%b %d, %Y - %I:%M%p", "%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %I:%M %p", "%m/%d/%Y %H:%M",
                "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s.replace("am", "AM").replace("pm", "PM"), fmt).replace(tzinfo=ET)
        except ValueError:
            pass
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=ET)
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        raise ParseError("A time on the page couldn't be read; the page layout may have changed.") from None


def et_clock(dt: datetime) -> str:
    return dt.astimezone(ET).strftime("%-I:%M %p")


def _known_town(town: str, county: str | None) -> str:
    """The town for display, only if it's on the built-in place list (a cell could hold anything)."""
    return places.town_display(town) if town and places.find_place(town, county) else ""


def _rec(**kw) -> dict:
    base = {"status": "active", "sensitive": False, "location_text": "", "loc_kind": "none", "town": "",
            "counties": [], "expires": None, "link": ""}
    base.update(kw)
    return base


def _cad_record(source, when, call_type, street, cross, town, county, agency=""):
    c = classify.classify_cad(call_type)
    if not c:
        return None
    typ, prio, sens = c
    if typ == "medical" or sens:
        loc, kind = "", "town"
    else:
        street_txt, kind = privacy.scrub_location(street)
        cross1 = re.sub(r"\s*\(.*?\)", "", (cross or "").split(" and ")[0]).strip()
        loc = f"{street_txt} near {privacy.title_case(cross1)}" if street_txt and cross1 and kind == "street" else street_txt
        kind = "intersection" if cross1 and kind == "street" else kind
    label = classify.neutral_label(call_type, typ, sens)
    where = _known_town(town, county) or f"{county} County"
    agency = privacy.clean(agency, 80).replace("Boone County Ambulance Authority", "Boone County Ambulance")
    summary = f"{label} reported at {et_clock(when)} in {where}" + (f"; {agency} responding." if agency else ".")
    key = f"{when.astimezone(ET):%Y-%m-%dT%H:%M}|{call_type}|{street}|{town}"
    return _rec(key=key, type=typ, priority=prio, sensitive=sens, reported=when, summary=summary,
                location_text=loc, loc_kind=kind, town=town, county=county)


# ---------- Boone County 911 (booneema.github.io/CAD) ----------
def boone_cad(source: dict, text: str, now: datetime, more=None) -> Parsed:
    found = [t for t in tables(text) if find_columns(t["headers"], {"time": ["time"], "incident": ["incident"]})
             .keys() >= {"time", "incident"}]
    if not found:
        raise ParseError("The calls table wasn't found; the page layout may have changed.")
    t = found[0]
    cols = find_columns(t["headers"], {"time": ["time"], "incident": ["incident"], "street": ["street"],
                                       "town": ["community", "city"], "cross": ["cross"], "agency": ["agenc", "respond"]})
    out = Parsed(lists_current=True)
    local_now = now.astimezone(ET)
    for row in t["rows"]:
        get = lambda f: row[cols[f]] if f in cols and cols[f] < len(row) else ""
        if not get("incident").strip():
            continue
        out.found += 1
        try:
            hh = datetime.strptime(get("time").strip(), "%I:%M %p")
        except ValueError:
            continue
        when = local_now.replace(hour=hh.hour, minute=hh.minute, second=0, microsecond=0)
        if when > local_now + timedelta(minutes=2):
            when -= timedelta(days=1)  # the page shows clock times only; a later clock time means yesterday
        rec = _cad_record(source, when, get("incident"), get("street"), get("cross"), get("town"),
                          source.get("county") or "Boone", get("agency"))
        if rec:
            out.records.append(rec)
    return out


# ---------- Metro 911 of Kanawha County live traffic calls ----------
def metro911_live(source: dict, text: str, now: datetime, more=None) -> Parsed:
    want = {"time": ["time"], "complaint": ["complaint"], "address": ["address"], "area": ["area"]}
    found = [t for t in tables(text) if find_columns(t["headers"], want).keys() >= {"time", "complaint"}]
    if not found:
        raise ParseError("The traffic calls tables weren't found; the page layout may have changed.")
    out = Parsed()
    county = source.get("county") or "Kanawha"
    for t in found:
        closed = "closed" in (t["context"] or "").lower()
        cols = find_columns(t["headers"], want)
        for row in t["rows"]:
            get = lambda f: row[cols[f]] if f in cols and cols[f] < len(row) else ""
            if not get("complaint").strip() or "no active calls" in " ".join(row).lower():
                continue
            out.found += 1
            when = parse_local(get("time"))
            typ, prio, sens = classify.classify_traffic(get("complaint"))
            loc, kind = privacy.scrub_location(get("address"))
            town = get("area")
            label = classify.neutral_label(get("complaint"), typ, sens)
            where = _known_town(town, county) or f"{county} County"
            out.records.append(_rec(
                key=f"{when:%Y-%m-%dT%H:%M}|{get('complaint')}|{loc}|{town}", type=typ, priority=prio, sensitive=sens,
                reported=when, status="closed" if closed else "active",
                summary=f"{label} reported at {et_clock(when)} in {where}; Metro 911 dispatched.",
                location_text=loc, loc_kind=kind, town=town, county=county))
    return out


# ---------- RSS helpers ----------
def _rss_items(text: str) -> list[dict]:
    try:
        root = SafeET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    except Exception as exc:  # defusedxml raises on entities and malformed XML alike
        raise ParseError("The feed isn't valid RSS or Atom.") from exc
    items = []
    atom = "{http://www.w3.org/2005/Atom}"
    for it in root.iter("item"):
        items.append({"title": it.findtext("title") or "", "description": it.findtext("description") or "",
                      "link": it.findtext("link") or "", "date": it.findtext("pubDate") or ""})
    for it in root.iter(atom + "entry"):
        link = it.find(atom + "link")
        items.append({"title": it.findtext(atom + "title") or "", "description": it.findtext(atom + "summary") or "",
                      "link": link.get("href", "") if link is not None else "",
                      "date": it.findtext(atom + "updated") or it.findtext(atom + "published") or ""})
    if not items and root.tag not in ("rss", atom + "feed") and root.find("channel") is None:
        raise ParseError("The feed has no items and doesn't look like RSS or Atom.")
    return items


def _safe_link(url: str) -> str:
    url = (url or "").strip()
    return url[:500] if urlsplit(url).scheme in ("http", "https") else ""


def _pick_town(text: str, county: str | None) -> tuple[str, str | None]:
    """First WV place named in the text (in the source's county if it has one) -> (town, county)."""
    for t in places.towns_in_text(text):
        p = places.find_place(t, county) if county else places.find_place(t)
        if p:
            return t, p["county"]
    return "", county


# ---------- Metro 911 alerts feed ----------
def rss_alerts(source: dict, text: str, now: datetime, more=None) -> Parsed:
    out = Parsed()
    county = source.get("county") or None
    for it in _rss_items(text)[:MAX_RECORDS]:
        body = privacy.clean(it["description"] or it["title"], 400)
        if not body:
            continue
        out.found += 1
        if re.search(r"\b(reopened|re-opened|update|cleared)\b", body, re.I):
            continue
        when = parse_local(it["date"]) if it["date"] else now
        if now - when > timedelta(hours=24):
            continue
        typ, prio, sens = classify.classify_traffic(body)
        town, cty = _pick_town(body, county)
        # Only the road and the mile number are kept, never the words between them.
        m = re.search(r"\b(I|US|WV|Route)[- ]?(\d{1,3})\b.{0,40}?(?:mile marker|MM)\s*(\d{1,3}(?:\.\d)?)", body[:400], re.I)
        loc = f"{m.group(1).upper() if m.group(1).lower() != 'route' else 'Route'}-{m.group(2)} near mile {m.group(3)}" if m else ""
        # The alert's own words can hold street numbers or names, so only the type, road and town are kept.
        where = _known_town(town, cty or county) or f"{cty or county or 'the'} County"
        out.records.append(_rec(
            key=f"{when:%Y-%m-%dT%H:%M}|{body[:60]}", type=typ, priority=prio, reported=when,
            status="active" if now - when < timedelta(hours=3) else "closed",
            summary=f"{classify.TYPE_LABEL[typ]}" + (f" on {loc}" if loc else "") + f" in {where}, "
                    f"per an alert from {source['name']} at {et_clock(when)}.",
            location_text=loc, loc_kind="milemarker" if loc else "town", town=town, county=cty or county or "",
            link=_safe_link(it["link"])))
    return out


# ---------- News feeds: keyword filter, generic wording, never the headline ----------
def rss_news(source: dict, text: str, now: datetime, more=None) -> Parsed:
    out = Parsed()
    county = source.get("county") or None
    for it in _rss_items(text)[:MAX_RECORDS]:
        out.found += 1
        title, desc = privacy.clean(it["title"]), privacy.clean(it["description"], 600)
        try:
            when = parse_local(it["date"])
        except ParseError:
            continue
        if now - when > timedelta(hours=24):
            continue
        c = classify.classify_news(title, desc)
        if not c:
            continue
        town, cty = _pick_town(f"{title} {desc}", county)
        cty = cty or county
        if not cty:
            continue  # can't place it in West Virginia
        typ, prio = c
        where = f"near {places.town_display(town)}, {cty} County" if town else f"in {cty} County"
        out.records.append(_rec(
            key=_safe_link(it["link"]) or f"{when.isoformat()}|{title[:60]}", type=typ, priority=prio, reported=when,
            status="active" if now - when < timedelta(hours=6) else "closed",
            summary=f"{classify.TYPE_LABEL[typ]} reported {where}, per {source['name']} at {et_clock(when)}. "
                    "Follow the link for details.",
            town=town, county=cty, link=_safe_link(it["link"])))
    return out


# ---------- WV511 travel delays ----------
# The page lists each event as a block of text, not a table:
#   "WV-95 Vehicle Crash" / "Last Updated: 12/04/2026 07:03:51 AM" / "County: Wood County" / "Description: ..."
WV511_TITLE = re.compile(r"^((?:I|US|WV|CR|SR)[- ]?\d+[A-Z]?(?:/\d+)?)\s*,?\s+(.{3,80})$")


def wv511(source: dict, text: str, now: datetime, more=None) -> Parsed:
    page = lines(text)
    if not any(x.lower().startswith("last updated:") for x in page):
        if re.search(r"no (current )?(travel )?delays|no events", " ".join(page[:400]), re.I):
            return Parsed(lists_current=True)
        raise ParseError("No travel delay entries were found; the page layout may have changed.")
    out = Parsed(lists_current=True)
    for i, line in enumerate(page):
        m = re.match(r"^Last Updated:\s*(.+)$", line, re.I)
        if not m or i == 0:
            continue
        out.found += 1
        t = WV511_TITLE.match(page[i - 1])
        if not t:
            continue
        route, kind = privacy.clean(t.group(1), 20).replace(" ", "-"), privacy.clean(t.group(2), 60)
        county = desc = None
        for nxt in page[i + 1:i + 6]:
            low = nxt.lower()
            if low.startswith("county:"):
                county = places.county_name(nxt.split(":", 1)[1])
            elif low.startswith("description:"):
                desc = nxt.split(":", 1)[1].strip()
            elif low.startswith("last updated:"):
                break
        if not county:
            continue
        try:
            when = parse_local(m.group(1))
        except ParseError:
            when = now
        if now - when > timedelta(days=7):
            continue
        c = classify.classify_511(kind, desc or "")
        if not c:
            continue
        typ, prio, sens = c
        paren = re.search(r"\((\d{1,6}\s+[^)]{2,60}|[^)]{2,60}\b(?:St|Street|Ave|Avenue|Rd|Road|Dr|Drive|Ln|Lane|Pike|Hwy|Blvd|Way|Ct|Run|Hollow)\.?)\)", desc or "")
        loc, loc_kind = privacy.scrub_location(paren.group(1)) if paren else ("", "none")
        mile = re.search(r"(?:MM|Mile Marker)\s*([\d.]+)", desc or "", re.I)
        if mile:
            loc, loc_kind = f"{route} near mile {mile.group(1)}", "milemarker"
        elif loc and route.lower() not in loc.lower():
            loc = f"{route}, {loc}"
        elif not loc:
            loc, loc_kind = route, "street"
        # Only the event type, road and county are kept; the free-text description isn't stored.
        summary = f"{kind} on {loc} in {county} County; reported to WV511, updated {et_clock(when)}."
        out.records.append(_rec(key=f"{route}|{county}|{kind}|{paren.group(1) if paren else ''}", type=typ,
                                priority=prio, reported=when, summary=summary, location_text=loc, loc_kind=loc_kind,
                                county=county))
    return out


# ---------- National Weather Service alerts (api.weather.gov) ----------
def _counties_from_same(codes) -> list[str]:
    by_fips = {v["fips"]: k for k, v in places.counties().items()}
    out = []
    for code in codes or []:
        fips = str(code)[-5:]
        if fips in by_fips and by_fips[fips] not in out:
            out.append(by_fips[fips])
    return out


def nws_alerts(source: dict, text: str, now: datetime, more=None) -> Parsed:
    try:
        data = json.loads(text)
        features = data["features"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ParseError("The alerts answer wasn't the expected JSON.") from exc
    out = Parsed(lists_current=True)
    for f in features[:MAX_RECORDS]:
        p = f.get("properties") or {}
        event = privacy.clean(p.get("event"), 80)
        if not event or p.get("messageType") == "Cancel" or event in ("Hazardous Weather Outlook",):
            continue
        counties = _counties_from_same((p.get("geocode") or {}).get("SAME"))
        if not counties:
            continue
        out.found += 1
        try:
            sent = parse_local(p.get("sent") or p.get("effective") or "")
        except ParseError:
            sent = now
        exp_text = p.get("ends") or p.get("expires")
        expires = parse_local(exp_text) if exp_text else None
        prio = 3 if re.search(r"Warning|Emergency", event) else (2 if "Watch" in event else 1)
        sender = privacy.clean(p.get("senderName"), 80) or "The National Weather Service"
        until = f" until {expires.astimezone(ET):%-I:%M %p %a}" if expires else ""
        names = ", ".join(counties[:6]) + (f" and {len(counties) - 6} more" if len(counties) > 6 else "")
        out.records.append(_rec(
            key=str(p.get("id") or f.get("id") or "")[:200] or f"{event}|{sent.isoformat()}", type="weather", priority=prio,
            reported=sent, expires=expires, summary=f"{sender} issued a {event} for {names} {'county' if len(counties) == 1 else 'counties'}{until}.",
            county=counties[0], counties=counties, loc_kind="county", link="https://www.weather.gov/"))
    return out


# ---------- NWS Local Storm Reports (api.weather.gov products) ----------
LSR_OFFICES = ("RLX", "PBZ", "LWX", "RNK")


def parse_lsr_text(text: str, office: str, now: datetime) -> list[dict]:
    lines = [x[:300] for x in (text or "").splitlines()[:5000]]
    recs = []
    for i, line in enumerate(lines[:-1]):
        m = re.match(r"^(\d{3,4} [AP]M)\s{2,}(.+?)\s{2,}(.+?)\s{2,}\d", line)
        nxt = lines[i + 1]
        m2 = re.match(r"^(\d{2}/\d{2}/\d{4})\s+(.*)$", nxt)
        if not m or not m2:
            continue
        rest = m2.group(2)
        st = re.search(r"\s([A-Z]{2})\s{2,}", rest + "  ")
        if not st or st.group(1) != "WV":
            continue
        county = places.county_name(rest[:st.start()].split("  ")[-1].strip() if "  " in rest[:st.start()].strip()
                                     else rest[:st.start()].strip())
        if not county:
            parts = [p for p in re.split(r"\s{2,}", rest[:st.start()].strip()) if p]
            county = places.county_name(parts[-1]) if parts else None
        if not county:
            continue
        try:
            when = datetime.strptime(f"{m2.group(1)} {m.group(1).zfill(7)}", "%m/%d/%Y %I%M %p").replace(tzinfo=ET)
        except ValueError:
            continue
        if now - when > timedelta(days=7):
            continue
        event = privacy.clean(m.group(2), 40)
        place = privacy.clean(m.group(3), 60)
        town = re.sub(r"^\d+(\.\d+)?\s+[NSEW]{1,3}\s+", "", place)
        prio = 3 if "tornado" in event.lower() else (2 if re.search(r"flood|tstm wnd dmg|wind damage", event, re.I) else 1)
        recs.append(_rec(
            key=f"{office}|{when.isoformat()}|{event}|{place}", type="weather", priority=prio, reported=when,
            status="active" if now - when < timedelta(hours=6) else "closed",
            summary=f"NWS storm report: {event.lower()} near {places.town_display(town) or town}, {county} County, "
                    f"at {et_clock(when)}.",
            town=town, county=county, loc_kind="town",
            link=f"https://forecast.weather.gov/product.php?site={office}&issuedby={office}&product=LSR"))
    return recs


def nws_lsr(source: dict, text: str, now: datetime, more=None) -> Parsed:
    """The source URL lists LSR products; `more` fetches each office's newest products."""
    out = Parsed()
    offices = (source.get("mapping") or {}).get("offices") or LSR_OFFICES
    for office in offices:
        if not re.fullmatch(r"[A-Z]{3}", office):
            continue
        listing = json.loads(more(f"https://api.weather.gov/products/types/LSR/locations/{office}"))
        for prod in (listing.get("@graph") or [])[:5]:
            issued = parse_local(prod.get("issuanceTime") or "")
            if now - issued > timedelta(days=2):
                break
            pid = str(prod.get("id") or "")
            if not re.fullmatch(r"[A-Za-z0-9-]{10,80}", pid):
                continue
            product = json.loads(more(f"https://api.weather.gov/products/{pid}"))
            recs = parse_lsr_text(product.get("productText") or "", office, now)
            out.found += len(recs)
            out.records.extend(recs)
    return out


# ---------- FEMA IPAWS archived alerts (OpenFEMA) ----------
def openfema_ipaws_url(source: dict, now: datetime) -> str:
    since = (now - timedelta(hours=6)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    f = (f"sent gt '{since}' and (contains(originalMessage,'Child Abduction') or contains(originalMessage,'Endangered Person')"
         " or contains(originalMessage,'Missing') or contains(originalMessage,'Blue Alert'))")
    base = source["url"].split("?")[0]
    return f"{base}?$filter={quote(f)}&$orderby={quote('sent desc')}&$top=50&$select=sent,id,info"


def openfema_ipaws(source: dict, text: str, now: datetime, more=None) -> Parsed:
    try:
        alerts = json.loads(text)["IpawsArchivedAlerts"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ParseError("The OpenFEMA answer wasn't the expected JSON.") from exc
    out = Parsed()
    for a in alerts[:MAX_RECORDS]:
        infos = a.get("info") or []
        info = infos[0] if infos else {}
        areas = info.get("area") or []
        codes = [g.get("value") for ar in areas for g in (ar.get("geocode") or [])
                 if str(g.get("name") or g.get("valueName") or "").upper() == "SAME"]
        counties = _counties_from_same(codes)
        if not counties:
            desc = " ".join(ar.get("areaDesc") or "" for ar in areas)
            counties = [c for c in (places.county_name(x) for x in re.findall(r"([A-Za-z .']+),\s*WV", desc)) if c]
        if not counties:
            continue
        out.found += 1
        event = privacy.clean(info.get("event"), 60)
        if re.search(r"child abduction|amber", event, re.I):
            typ, prio, label = "missing", 3, "AMBER Alert"
        elif re.search(r"blue alert", event, re.I):
            typ, prio, label = "police", 3, "Blue Alert"
        else:
            typ, prio, label = "missing", 2, "Missing endangered person alert"
        sent = parse_local(a.get("sent") or "")
        exp = info.get("expires")
        agency = privacy.clean(info.get("senderName"), 80) or "a West Virginia agency"
        names = ", ".join(counties[:6])
        out.records.append(_rec(
            key=str(a.get("id"))[:200], type=typ, priority=prio, reported=sent, expires=parse_local(exp) if exp else None,
            summary=f"{label} issued by {agency} for {names} {'county' if len(counties) == 1 else 'counties'} "
                    f"at {et_clock(sent)}. Follow official channels for details.",
            county=counties[0], counties=counties, loc_kind="county",
            link="https://www.fema.gov/openfema-data-page/ipaws-archived-alerts-v1"))
    return out


# ---------- generic types, configured with a field mapping on the Sources page ----------
def _dig(obj, path: str):
    for part in [p for p in (path or "").split(".") if p]:
        if isinstance(obj, list) and part.isdigit():
            obj = obj[int(part)] if int(part) < len(obj) else None
        elif isinstance(obj, dict):
            obj = obj.get(part)
        else:
            return None
    return obj


def _generic_rows(source, rows, now, lists_current):
    m = source.get("mapping") or {}
    county_default = places.county_name(source.get("county"))
    out = Parsed(lists_current=lists_current)
    for get in rows[:MAX_RECORDS]:
        call_type = str(get(m.get("type_field")) or "")
        if not call_type.strip():
            continue
        out.found += 1
        when = now
        if m.get("time_field") and get(m.get("time_field")):
            try:
                when = parse_local(str(get(m["time_field"])))
            except ParseError:
                when = now
        county = places.county_name(str(get(m.get("county_field")) or "")) or county_default
        if not county:
            continue
        rec = _cad_record(source, when, call_type, str(get(m.get("location_field")) or ""), "",
                          str(get(m.get("town_field")) or ""), county)
        if rec:
            out.records.append(rec)
    return out


def json_mapping(source: dict, text: str, now: datetime, more=None) -> Parsed:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ParseError("The answer isn't JSON.") from exc
    items = _dig(data, (source.get("mapping") or {}).get("list_path", ""))
    if not isinstance(items, list):
        raise ParseError("The list path doesn't point to a list in this JSON.")
    rows = [(lambda it: (lambda f: _dig(it, f) if f else None))(it) for it in items]
    return _generic_rows(source, rows, now, bool((source.get("mapping") or {}).get("lists_current")))


def html_table(source: dict, text: str, now: datetime, more=None) -> Parsed:
    m = source.get("mapping") or {}
    wanted = {k: [m[k].lower()] for k in ("type_field", "time_field", "location_field", "town_field", "county_field") if m.get(k)}
    if "type_field" not in wanted:
        raise ParseError("Set which column holds the call or event type.")
    found = [t for t in tables(text) if "type_field" in find_columns(t["headers"], wanted)]
    if not found:
        raise ParseError("No table on the page has a column matching the call type column you named.")
    t = found[0]
    cols = find_columns(t["headers"], wanted)
    # each row becomes {column name as typed in the mapping: cell text}; the mapping then reads it by that name
    rows = [{m[k]: r[i] for k, i in cols.items() if i < len(r)}.get for r in t["rows"]]
    return _generic_rows(source, rows, now, bool(m.get("lists_current")))


TYPES = {
    "boone_cad": ("Boone County CAD page", boone_cad),
    "metro911_live": ("Metro 911 live traffic calls page", metro911_live),
    "rss_alerts": ("Agency alerts feed (RSS)", rss_alerts),
    "rss_news": ("News or press release feed (RSS/Atom)", rss_news),
    "wv511": ("WV511 travel delays page", wv511),
    "nws_alerts": ("NWS alerts (api.weather.gov)", nws_alerts),
    "nws_lsr": ("NWS Local Storm Reports (api.weather.gov)", nws_lsr),
    "openfema_ipaws": ("FEMA IPAWS alerts (OpenFEMA)", openfema_ipaws),
    "json_mapping": ("JSON with field mapping", json_mapping),
    "html_table": ("HTML table with field mapping", html_table),
}
URL_BUILDERS = {"openfema_ipaws": openfema_ipaws_url}
GENERIC = {"json_mapping", "html_table", "rss_news", "rss_alerts"}
