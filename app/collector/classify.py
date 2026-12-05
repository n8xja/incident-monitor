"""Incident types, priorities and neutral labels. Rules ported from the hosted collector."""
from __future__ import annotations

import re

TYPES = ["violent", "police", "fire", "medical", "crash", "closure", "hazmat", "weather", "missing", "other"]
TYPE_LABEL = {"violent": "Violent incident", "police": "Police activity", "fire": "Fire", "medical": "Medical call",
              "crash": "Traffic crash", "closure": "Road closure or hazard", "hazmat": "Hazardous materials",
              "weather": "Weather alert", "missing": "Missing person alert", "other": "Other incident"}

BOONE_EXCLUDE = re.compile(
    r"^(|traffic stop|ems pager test|.*\btest\b.*|attempt to serve|call compla\w*|transport.*|interfacility transport|"
    r"arrest|investigations?|found property|assist|911 hang up|information|records? check|civil (process|paper)s?)$", re.I)
MEDICAL = re.compile(
    r"sick|breath|chest|pain|fall|medical|abdominal|bleed|injured person|unknown problem|suicid|overdose|seizure|stroke|"
    r"diabet|allerg|unconscious|faint|syncope|cardiac|heart|psych|mental|lift|ems|ambulance|back pain|headache|"
    r"hemorrhage|pregnan|choking|heat|cold exposure|poison", re.I)
SENSITIVE_POLICE = re.compile(r"domestic|sexual|rape|juvenile|child|welfare|mental|runaway|protective order|harass", re.I)


def classify_911(c: str):
    """Full call-type list (Boone and admin-added 911 tables). Returns (type, priority, sensitive) or None to skip."""
    t = (c or "").lower()
    if BOONE_EXCLUDE.match((c or "").strip()):
        return None
    if re.search(r"shoot|shot|stab|homicide|gunshot", t):
        return "violent", 3, False
    if re.search(r"assault|robbery|armed|weapon|fight", t):
        return "violent", 2, False
    if re.search(r"mvc.*(injur|entrap|fatal)|collision.*(injur|entrap)|accident.*(injur|entrap|fatal)|pedestrian", t):
        return "crash", 3, False
    if re.search(r"mvc|collision|accident|wreck|crash", t):
        return "crash", 2, False
    if re.search(r"structure fire|house fire|building fire|commercial fire|residential fire", t):
        return "fire", 3, False
    if re.search(r"gas leak|hazmat|hazardous|spill|odor of gas|carbon monoxide", t):
        return "hazmat", 2, False
    if re.search(r"fire alarm|smoke", t):
        return "fire", 1, False
    if re.search(r"fire", t):
        return "fire", 2, False
    if re.search(r"missing|amber|silver alert", t):
        return "missing", 2, True
    if MEDICAL.search(t):
        return "medical", (2 if re.search(r"cardiac|unconscious|not breathing|cpr|arrest", t) else 1), True
    if SENSITIVE_POLICE.search(t):
        return "police", (2 if "domestic" in t else 1), True
    if re.search(r"traffic hazard|tree|debris|road ?block|wire|closed|closure", t):
        return "closure", 1, False
    if re.search(r"burglary(?! alarm)|break ?in|shots", t):
        return "police", 2, False
    if re.search(r"trespass|suspicious|theft|stolen|disturb|alarm|atl|vandal|fraud|shoplift|warrant|dui|reckless|noise|fireworks|police", t):
        return "police", 1, False
    if re.search(r"animal", t):
        return "other", 1, False
    return "other", 1, True


def classify_kanawha(c: str):
    t = (c or "").lower()
    if "pedestrian" in t or "injur" in t or "entrap" in t or "fatal" in t:
        return "crash", 3, False
    if "accident" in t or "collision" in t:
        return "crash", 2, False
    if "fire" in t:
        return "fire", 2, False
    if "closed" in t or "closure" in t or "shut down" in t:
        return "closure", 2, False
    if "hazmat" in t or "chemical" in t:
        return "hazmat", 3, False
    if "flood" in t or "weather" in t or "fog" in t:
        return "weather", 1, False
    if "disabled" in t or "service" in t:
        return "other", 1, False
    return "other", 1, False


def classify_511(kind: str, desc: str = ""):
    t = f"{kind} {desc}".lower()
    if re.search(r"construction|paving|patching|mowing|utility|permit|bridge (work|inspection|deck|joint|construction)|"
                 r"ditch|resurfac|widening|maintenance", (kind or "").lower()):
        if re.search(r"road closed|road closures?|ramp closed|both directions closed|full closure|closed with detour", t):
            return "closure", 1, False
        return None
    if "congestion" in t:
        return None
    if "crash" in t or "collision" in t or "accident" in t:
        return "crash", (3 if re.search(r"closed|injur|fatal", t) else 2), False
    if re.search(r"hazmat|hazardous|spill", t):
        return "hazmat", 3, False
    if "fire" in t:
        return "fire", 2, False
    if re.search(r"washed out|road closed|closure|slide|flood|downed|tree|wire", t):
        return "closure", (2 if re.search(r"closed|washed", t) else 1), False
    return "other", 1, False


# News and press releases: keep only specific public-safety events, never court/arrest stories.
NEWS_SKIP = re.compile(
    r"\b(arrest\w*|charged|charges|indict\w*|sentenc\w*|plea|pleads|guilty|court|trial|lawsuit|sues|jury|judge|"
    r"convicted|wanted|warrant|booked|mugshot|obituar\w*|election|legislat\w*|funding|grant|budget|candidate|"
    r"recruit\w*|training|ceremony|award|anniversary|festival|game|season|coach|school board|meeting|"
    r"located|found safe|found|cancel\w*|update[ds]?|reopen\w*|trunk or treat)\b", re.I)
NEWS_TYPES = [
    (re.compile(r"\b(crash|collision|wreck|overturned|pedestrian struck)\b", re.I), "crash", 2),
    (re.compile(r"\b(shooting|shot|stabb\w*|homicide|killed|standoff)\b", re.I), "violent", 3),
    (re.compile(r"\b(fire|blaze|burn\w*|explosion)\b", re.I), "fire", 2),
    (re.compile(r"\b(hazmat|chemical|gas leak|spill|evacuat\w*)\b", re.I), "hazmat", 2),
    (re.compile(r"\b(amber alert|missing|endangered)\b", re.I), "missing", 2),
    (re.compile(r"\b(flood\w*|tornado|storm damage|landslide|mudslide|power outage\w*)\b", re.I), "weather", 2),
    (re.compile(r"\b(road closed|closure|lanes? closed|bridge closed)\b", re.I), "closure", 1),
]


def classify_news(text: str):
    """(type, priority) for a public-safety news item, or None to skip it."""
    if not text or NEWS_SKIP.search(text):
        return None
    for pattern, typ, prio in NEWS_TYPES:
        if pattern.search(text):
            return typ, prio
    return None


# Words that may appear in a call-type label shown to people. A label containing any other word (which could
# be a name, as in "ATL JOHN DOE") is replaced by the generic label for its type.
LABEL_WORDS = set("""
accident accidents alarm alarms animal arrest assault assist attempt auto bomb brush building burglary business
call car carbon check collision commercial complaint crash crashes damage debris dead disabled disturbance
dispute domestic down driving dui dwelling elevator emergency entrapment explosion fall fight fire fireworks
flood flooding fluid fuel gas grass hazard hazardous hazmat house hit illegal in injured injuries injury
intoxicated investigation involved juvenile landing leak lift line lines locate lockout medical minor
missing monoxide motor mvc noise odor of on or out outside overturned parking pedestrian person persons
police power property prowler public rescue residential road robbery roadway run service shooting shots
shoplifting slide smoke spill stabbing stolen stop structure suspicious tanker theft threat traffic trash
tree trees trespass trespassing unknown unsecure utility vandalism vehicle vehicles violation warrant water
weapon welfare wire wires with without woods wreck
""".split())


def neutral_label(raw: str, typ: str, sensitive: bool) -> str:
    if typ == "medical":
        return "Medical call"
    if sensitive and typ == "police":
        return "Police call"
    if sensitive:
        return TYPE_LABEL[typ]
    r = (raw or "").strip()
    r = re.sub(r"\bw/\s*", "with ", r, flags=re.I)
    r = re.sub(r"\bMVC\b", "Vehicle collision", r, flags=re.I)
    r = re.sub(r"\bATL\b", "Attempt to locate", r)
    r = re.sub(r"[^\w ,/&()'-]", "", r)[:60].strip()
    words = re.findall(r"[a-z]+", r.lower())
    if not words or any(w not in LABEL_WORDS for w in words):
        return TYPE_LABEL[typ]
    return r[:1].upper() + r[1:].lower()


# Names used by the parsers.
classify_cad = classify_911          # full 911 call-type lists (Boone, admin-added tables and feeds)
classify_traffic = classify_kanawha  # Metro 911 traffic calls and its alert messages
_classify_news_text = classify_news


def classify_news(title: str, desc: str = ""):  # noqa: F811
    """(type, priority) for a public-safety news item, or None to skip it."""
    return _classify_news_text(f"{title or ''}. {desc or ''}")
