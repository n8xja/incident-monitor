"""The one catalogue of database-stored settings.

Each entry defines type, default, allowed range, group and help text. The admin Settings page,
validation, the setup checklist, the "About this page" text and CUSTOMIZING.md all come from here.
Security floors (min/max) are enforced in code and cannot be crossed from the page.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

GROUPS = ["Branding", "Collection", "Retention", "Display", "Map", "Access", "Sign-in", "Errors"]

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
EMAIL = re.compile(r"^[^@\s<>\"']{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
BRAND_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.(png|jpg|jpeg|webp|svg)$")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class Setting:
    key: str
    group: str
    label: str
    help: str
    kind: str  # text, int, bool, choice, color, email, url_tiles, cidr_list, brand_file, icon
    default: Any
    min: int | None = None
    max: int | None = None
    maxlen: int = 200
    choices: tuple[str, ...] = field(default_factory=tuple)
    sensitive: bool = False  # changing it asks for the admin's MFA code again

    def validate(self, raw: str) -> Any:
        """Turn form text into a stored value, or raise ValueError with a plain-English reason."""
        text = (raw or "").strip()
        if self.kind in ("text", "icon"):
            if len(text) > self.maxlen:
                raise ValueError(f"Keep it to {self.maxlen} characters or fewer.")
            if CONTROL.search(text):
                raise ValueError("Remove line breaks and control characters.")
            return text
        if self.kind == "int":
            try:
                value = int(text)
            except ValueError:
                raise ValueError("Enter a whole number.") from None
            if self.min is not None and value < self.min:
                raise ValueError(f"The lowest allowed value is {self.min}.")
            if self.max is not None and value > self.max:
                raise ValueError(f"The highest allowed value is {self.max}.")
            return value
        if self.kind == "bool":
            if text.lower() in ("1", "true", "on", "yes"):
                return True
            if text.lower() in ("", "0", "false", "off", "no"):
                return False
            raise ValueError("Choose on or off.")
        if self.kind == "choice":
            if text not in self.choices:
                raise ValueError("Choose one of: " + ", ".join(self.choices) + ".")
            return text
        if self.kind == "color":
            if not HEX.match(text):
                raise ValueError("Enter a colour like #2f6fdf.")
            return text.lower()
        if self.kind == "email":
            if text and not EMAIL.match(text):
                raise ValueError("Enter an email address like monitor@example.org.")
            return text
        if self.kind == "url_tiles":
            if not text:
                return ""
            parts = urlsplit(text)
            if parts.scheme != "https" or not parts.netloc:
                raise ValueError("The tile address must start with https://")
            wild = parts.netloc.startswith("{s}.")
            host = parts.netloc[4:] if wild else parts.netloc
            m = re.fullmatch(r"([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)(?::(\d{1,5}))?", host)
            if "@" in parts.netloc or not m or (m.group(2) and not 0 < int(m.group(2)) <= 65535):
                raise ValueError("The server part must be a full host name such as tiles.example.org "
                                 "(optionally starting with {s}.) and an optional port.")
            if not all(t in text for t in ("{z}", "{x}", "{y}")):
                raise ValueError("The tile address must contain {z}, {x} and {y}.")
            if len(text) > 300 or CONTROL.search(text) or any(c in text for c in "\"'<> "):
                raise ValueError("That tile address contains characters that aren't allowed.")
            return text
        if self.kind == "cidr_list":
            if not text:
                return ""
            nets = []
            for part in re.split(r"[,\s]+", text):
                if not part:
                    continue
                try:
                    net = ipaddress.ip_network(part, strict=False)
                except ValueError:
                    raise ValueError(f"'{part}' isn't a valid address or network.") from None
                # Trusted proxies are a handful of machines, never a whole network: anything wider lets
                # ordinary browsers on it claim any address.
                if net.prefixlen < (28 if net.version == 4 else 124):
                    raise ValueError(f"'{part}' is too wide. List each proxy's address (at most /28 for IPv4, /124 for IPv6).")
                nets.append(str(net))
            if len(nets) > 20:
                raise ValueError("List 20 networks or fewer.")
            return ", ".join(nets)
        if self.kind == "brand_file":
            if text and not BRAND_FILE.match(text):
                raise ValueError("Use a file name from the branding folder, ending .png, .jpg, .webp or .svg.")
            return text
        raise ValueError("Unknown setting type.")  # pragma: no cover


SETTINGS: list[Setting] = [
    # Branding
    Setting("brand_name", "Branding", "Name", "Shown in the header and browser tab.", "text", "WV Incident Monitor", maxlen=60),
    Setting("brand_org", "Branding", "Organization", "Shown under the name. Leave blank to hide.", "text", "", maxlen=80),
    Setting("brand_tagline", "Branding", "Tagline", "A short line under the name.", "text", "", maxlen=120),
    Setting("brand_footer", "Branding", "Footer text", "Shown at the bottom of every page, above the required notices.", "text", "", maxlen=200),
    Setting("brand_logo", "Branding", "Logo file", "A file name in the branding/ folder on the server, e.g. logo.png. Blank shows the icon instead.", "brand_file", ""),
    Setting("brand_icon", "Branding", "Icon", "An emoji, or a file name in the branding/ folder.", "icon", "\U0001F5FA", maxlen=84),
    Setting("brand_color", "Branding", "Brand colour", "Used for buttons, links and highlights in both themes.", "color", "#2f6fdf"),
    Setting("theme", "Branding", "Starting theme", "What people see first. Each person can switch; their browser remembers.", "choice", "dark", choices=("auto", "light", "dark")),
    # Collection
    Setting("fetch_contact", "Collection", "Contact email for sources", "Sent with every request so source owners can reach you. NWS requires one. Collection waits until this is set.", "email", "", maxlen=255),
    Setting("fetch_max_mb", "Collection", "Largest page to download (MB)", "Bigger responses are refused.", "int", 5, min=1, max=50),
    Setting("fetch_timeout_s", "Collection", "Wait for a source (seconds)", "A source slower than this counts as a failed run.", "int", 20, min=5, max=120),
    # Retention
    Setting("incident_retention_days", "Retention", "Keep incidents (days)", "Older incidents are deleted every night.", "int", 7, min=1, max=90),
    Setting("raw_retention_hours", "Retention", "Keep original source pages (hours)", "For fixing sources. They can contain exact addresses and names, so they're stored where only the collector can see them, and read on the server with show-source.sh. 0 keeps none.", "int", 24, min=0, max=168),
    Setting("source_run_retention_days", "Retention", "Keep source run history (days)", "Shown on the Coverage page.", "int", 30, min=7, max=365),
    Setting("audit_retention_days", "Retention", "Keep the audit log and sign-in attempts (days)", "Evidence of who did what. At least 90 days.", "int", 365, min=90, max=3650, sensitive=True),
    # Display
    Setting("refresh_seconds", "Display", "Refresh the map every (seconds)", "How often open pages ask for new incidents.", "int", 60, min=15, max=600),
    Setting("live_max_age_min", "Display", "\"Live\" only if data is newer than (minutes)", "Older data is labelled with its age instead.", "int", 10, min=2, max=120),
    Setting("alert_min_priority", "Display", "Pop-up alerts for priority", "Incidents at or above this priority (1 to 3) pop up.", "int", 3, min=1, max=3),
    Setting("wall_cycle_seconds", "Display", "Wall display cycle (seconds)", "How long the wall view stays on each county group.", "int", 30, min=10, max=600),
    # Map
    Setting("map_tile_attribution", "Map", "Base map credit", "Shown in the map corner when a tile address is set, e.g. \"© OpenStreetMap contributors\". Most tile servers require one.", "text", "", maxlen=120),
    Setting("map_tile_url", "Map", "Base map tile address", "Blank uses no outside map tiles (county outlines and interstates only). If set, viewers' browsers fetch tiles from that https server, for example an OpenStreetMap tile server you're allowed to use, and the page's security policy allows images from it.", "url_tiles", "", maxlen=300, sensitive=True),
    # Access
    Setting("trusted_proxies", "Access", "Trusted upstream proxies", "Only if another proxy or load balancer sits in front of this server: list its addresses so guests' real addresses are used. Leave blank otherwise.", "cidr_list", "", maxlen=500, sensitive=True),
    # Sign-in
    Setting("session_idle_min", "Sign-in", "Sign out after idle (minutes)", "Between 5 and 240.", "int", 30, min=5, max=240, sensitive=True),
    Setting("lockout_attempts", "Sign-in", "Lock an account after failed attempts", "Between 3 and 10.", "int", 5, min=3, max=10, sensitive=True),
    Setting("lockout_min", "Sign-in", "Lockout length (minutes)", "Between 5 and 1440.", "int", 15, min=5, max=1440, sensitive=True),
    # Errors
    Setting("show_tracebacks", "Errors", "Show error details to signed-in admins", "For troubleshooting only. Guests and viewers never see them.", "bool", False, sensitive=True),
]

BY_KEY = {s.key: s for s in SETTINGS}
