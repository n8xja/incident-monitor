"""Text for each page's "About this page: what's included, and what isn't" box.
Built from live settings so the numbers always match this installation."""
from __future__ import annotations


def about(page: str, s: dict, extra: dict | None = None) -> dict:
    extra = extra or {}
    if page == "home":
        return {
            "included": [
                f"Incidents from active sources, kept {s['incident_retention_days']} days; open incidents first, then newest.",
                "Reports from different sources about the same event are merged into one incident.",
                f"The page refreshes every {s['refresh_seconds']} seconds. \"Live\" appears only when the newest "
                f"collection is under {s['live_max_age_min']} minutes old.",
            ],
            "excluded": [
                "House numbers (shown as the 100 block), names, phone numbers and medical details: removed before "
                "anything is stored. Items that still look like they hold one are held back entirely.",
                "Medical and other sensitive calls: shown as a generic label at town level only.",
                "News headlines and alert wording: news items show only the type, place and a link.",
                "Exact spots: places are mapped to a town or county centre from a built-in list, so no address is "
                "sent anywhere.",
                "Sources that are paused, and sources whose terms of use forbid automated collection.",
                "Kanawha's police, fire and medical calls: Metro 911 publishes only its traffic calls item by item.",
            ],
        }
    if page == "map":
        return {
            "included": [
                "Open incidents, plus closed ones inside the time window you choose (up to 7 days).",
                "Reports from different sources about the same event are merged; the number on a marker is how "
                "many sources reported it.",
                f"New incidents appear every {s['refresh_seconds']} seconds without reloading. Priority "
                f"{s['alert_min_priority']} and above pop up as alerts (with a chime once you've clicked the page).",
                "A dashed ring means the spot is approximate: the marker sits at the town or county centre.",
            ],
            "excluded": [
                "Exact addresses, names, phone numbers and medical details are never stored, so they can't be shown.",
                "Medical and other sensitive calls show only a generic label at town level.",
                "News headlines and alert wording; article links are shown to signed-in users only.",
                "Base map streets: the map shows county outlines and interstates only, unless an admin sets a tile server.",
            ],
        }
    if page == "incident":
        return {
            "included": ["Every report merged into this incident, with its source and link."],
            "excluded": ["Exact addresses, names and medical details are never stored, so they can't be shown here."],
        }
    if page == "coverage":
        return {
            "included": [
                "Every source, whether it's active, its last run and last success, and what it found.",
                "Counties with and without a live 911 source.",
            ],
            "excluded": [f"Run history older than {s['source_run_retention_days']} days.",
                         "Retired sources (admins can see them on Admin > Sources)."],
        }
    if page == "sources":
        return {
            "included": ["Every source: built-in ones and those added here, with type, state and last run.",
                         "Adding or changing a source asks for your MFA code; every change is in the audit log."],
            "excluded": ["Sources that need custom code (pages no column or path mapping can describe) can't be "
                         "added here; they arrive in an update.",
                         "Addresses on your own network, and plain http unless you tick the box."],
        }
    if page == "settings":
        return {
            "included": ["Every setting stored in the database, with its default and who last changed it.",
                         "Settings marked with a lock ask for your MFA code again."],
            "excluded": ["Server address, ports and time zone: those live in .env on the server because the "
                         "containers need them before the database exists."],
        }
    if page == "access":
        return {
            "included": ["Networks whose browsers can view the map, feed, incident details, Coverage and "
                         "Wall Display without signing in.",
                         f"Your browser's address as this server sees it: {extra.get('ip') or 'unknown'}."],
            "excluded": ["Admin pages, Sources, Settings, Access, \"Collect now\" and CSV downloads always need sign-in.",
                         "Networks wider than /8 (IPv4) or /32 (IPv6), and the whole internet, are refused."],
        }
    if page == "audit":
        return {
            "included": ["Sign-in events, account, MFA, setting and access changes, exports and collect-now requests.",
                         f"Entries from the last {s['audit_retention_days']} days."],
            "excluded": ["Passwords, MFA secrets and recovery codes are never recorded.",
                         "Guest page views are recorded only in nginx's access log, by address."],
        }
    if page == "users":
        return {
            "included": ["Every account, its roles, MFA status and whether it is locked or disabled."],
            "excluded": ["Accounts are added, reset and removed only from the server with add-user.sh."],
        }
    return {"included": [], "excluded": []}
