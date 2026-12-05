"""What a source test is tied to. Shared by the web app and the collector so both compute it the same way."""
from __future__ import annotations

import hashlib
import json


def source_fingerprint(s: dict) -> str:
    body = json.dumps([s["url"], s["source_type"], s.get("mapping") or {}, s.get("county") or "",
                       int(s.get("allow_http") or 0)], sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()[:16]
