"""Text for each page's "About this page: what's included, and what isn't" box.
Built from live settings so the numbers always match this installation."""
from __future__ import annotations


def about(page: str, s: dict, extra: dict | None = None) -> dict:
    extra = extra or {}
    if page == "home":
        return {
            "included": [
                f"Incidents from the last {s['incident_retention_days']} days, from public sources only, newest first.",
                f"The page checks for new incidents every {s['refresh_seconds']} seconds.",
                f"\"Live\" appears only when the newest collection is under {s['live_max_age_min']} minutes old.",
            ],
            "excluded": [
                "House numbers, names, phone numbers and medical details: removed before anything is stored.",
                "Sensitive calls are shown at town level only.",
                "Sources whose terms of use forbid automated collection.",
                "Collection from sources starts in the next release; until then this page has nothing to show.",
            ],
        }
    if page == "coverage":
        return {
            "included": [
                "Whether the collector is running, and when it last checked in.",
                "Each source's last run, rows found and errors (from the next release).",
            ],
            "excluded": [f"Run history older than {s['source_run_retention_days']} days."],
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
