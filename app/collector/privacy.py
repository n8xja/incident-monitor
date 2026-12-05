"""Privacy rules, ported unchanged from the hosted collector and tightened where Claude used to read text.

- House numbers become "<N>00 block of <street>"; phone numbers are removed.
- Medical and other sensitive calls keep only the town and a generic label.
- Free text from news, alerts and press releases is never stored: summaries are built from the type,
  place and source only.
- A final scan refuses any record that still looks like it holds a name, house number, phone number or
  medical detail.
"""
from __future__ import annotations

import html
import re

PHONE = re.compile(r"\(?\b\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b")
HOUSE = re.compile(r"^\s*@?\s*(-?\d(?:-?\d)*-?)\s+(?:BLK\s+)?(.+)$", re.I)
SENSITIVE_WORDS = re.compile(
    r"\b(overdose|suicid\w*|cardiac|stroke|seizure|diabetic|pregnan\w*|labor|psych\w*|mental|unconscious|"
    r"breathing|chest pain|bleeding|sick|abdominal|allerg\w*|sexual|rape|juvenile|child abuse)\b", re.I)
NAMEISH = re.compile(
    r"\b(Mr|Mrs|Ms|Deputy|Trooper|Officer|Sgt|Lt|Capt|Chief|Sheriff)\.?\s+[A-Z][a-z]+"
    r"|\b[A-Z][a-z]+\s+[A-Z]\.\s+[A-Z][a-z]+"
    r"|\b[A-Z][a-z]+,\s+\d{1,2},")
STREET_WORDS = r"(St|Street|Ave|Avenue|Rd|Road|Dr|Drive|Ln|Lane|Ct|Court|Way|Blvd|Pike|Hwy|Highway|Pl|Place|Cir|Circle|Ter|Trl|Run|Hollow|Holw)"
HOUSE_IN_TEXT = re.compile(rf"(^|\s)\d{{1,6}}\s+(?!block\b)[A-Za-z][\w'.-]*(\s+[A-Za-z][\w'.-]*){{0,3}}\s+{STREET_WORDS}\b", re.I)


def title_case(s: str) -> str:
    s = re.sub(r"\s+", " ", (s or "").strip())
    if re.search(r"[a-z]", s):
        return s
    out = " ".join(w.capitalize() for w in s.lower().split())
    out = re.sub(r"\b(Ne|Nw|Se|Sw|N|S|E|W)\b", lambda m: m.group(1).upper(), out)
    out = re.sub(r"\bI-?(\d+)([NSEW])?\b",
                 lambda m: "I-" + m.group(1) + (" " + m.group(2).upper() if m.group(2) else ""), out, flags=re.I)
    out = re.sub(r"\b(Eb|Wb|Nb|Sb)\b", lambda m: m.group(1).upper(), out)
    return out


def block_of(numtxt: str):
    digits = re.sub(r"\D", "", numtxt or "")
    if not digits:
        return None
    return (int(digits) // 100) * 100


def scrub_location(addr: str | None) -> tuple[str, str]:
    """Return (location_text, kind). Never returns a house number."""
    a = html.unescape(addr or "").strip().strip(",")
    a = PHONE.sub("", a)
    if not a:
        return "", "none"
    a = re.sub(r"\s+", " ", a)
    a = re.sub(r"^-?(\d(?:-\d)+)-?(?=\s)", lambda m: m.group(1).replace("-", ""), a)  # Metro 911 writes -2-2-3-
    m = re.match(r"^(\d{1,3})\s+(I-?\d+)\s*([NSEW]B?)?\b(?:\s+[\d/ .]+)?$", a, re.I)
    if m:
        road = m.group(2).upper().replace("-", "")
        d = (m.group(3) or "").upper().rstrip("B")
        dname = {"N": "northbound", "S": "southbound", "E": "eastbound", "W": "westbound"}.get(d, "")
        return re.sub(r"\s+", " ", f"{road[0]}-{road[1:]} {dname} near mile {m.group(1)}").strip(), "milemarker"
    if "&" in a or " and " in a.lower() or a.lower().startswith("intersection"):
        parts = re.split(r"\s*(?:&|\band\b)\s*", a, flags=re.I)
        parts = [title_case(re.sub(r"^\d+\s+", "", p)) for p in parts if p.strip()]
        return " & ".join(parts[:2]), "intersection"
    mb = re.match(r"^(\d+)\s+block\s+of\s+(.+)$", a, re.I)
    if mb:
        return f"{block_of(mb.group(1))} block of {title_case(mb.group(2))}", "block"
    m = HOUSE.match(a)
    if m:
        blk = block_of(m.group(1))
        street = re.sub(r"\s+[A-DF-MO-RT-VX-Z]$", "", m.group(2).strip())
        street = re.sub(r",.*$", "", street)
        if blk is not None:
            return f"{blk} block of {title_case(street)}", "block"
    a = re.sub(r"^\s*@\s*", "", a)
    a = re.sub(r"\b\d{2,6}\b(?=\s+[A-Za-z])", "", a).strip()
    return title_case(a), "street"


def scan(rec: dict) -> list[str]:
    """Problems that block storing a record. Empty list means it may be stored."""
    fields = [str(rec.get(k) or "") for k in ("summary", "location_text", "town")]
    text = " | ".join(fields)
    issues = []
    if PHONE.search(text):
        issues.append("phone")
    if HOUSE_IN_TEXT.search(rec.get("location_text") or "") or HOUSE_IN_TEXT.search(rec.get("summary") or ""):
        issues.append("house-number")
    if any(NAMEISH.search(f) for f in fields):
        issues.append("name")
    if rec.get("type") == "medical" and (rec.get("location_text") or SENSITIVE_WORDS.search(rec.get("summary") or "")):
        issues.append("medical-detail")
    if rec.get("sensitive") and rec.get("location_text"):
        issues.append("sensitive-location")
    return issues


CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def clean(value, limit: int = 200) -> str:
    """Plain one-line text: tags and entities removed, whitespace collapsed, cut to the limit."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))
    text = CONTROL.sub(" ", text)
    return " ".join(text.split())[:limit].strip()
