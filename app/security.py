"""Shared guards. Each class of mistake is handled once, here, and used everywhere."""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import secrets
import time
from pathlib import Path

import bcrypt
import pyotp

from app import config
from app.settings_schema import BRAND_FILE

# ---------- passwords ----------
MIN_PASSWORD_BYTES = 12
MAX_PASSWORD_BYTES = 72  # bcrypt's limit
_DUMMY_HASH = bcrypt.hashpw(b"not-a-real-password-for-timing", bcrypt.gensalt(12))


def password_problem(password: str) -> str | None:
    n = len(password.encode("utf-8"))
    if n < MIN_PASSWORD_BYTES:
        return f"Use at least {MIN_PASSWORD_BYTES} characters."
    if n > MAX_PASSWORD_BYTES:
        return f"Use at most {MAX_PASSWORD_BYTES} bytes (fewer if you use accented letters or emoji)."
    return None


def hash_password(password: str) -> str:
    problem = password_problem(password)
    if problem:
        raise ValueError(problem)
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(12)).decode()


def check_password(password: str, stored: str | None) -> bool:
    """Always does one bcrypt comparison, so unknown users take as long as known ones."""
    data = password.encode("utf-8")[:MAX_PASSWORD_BYTES]
    if not stored:
        bcrypt.checkpw(data, _DUMMY_HASH)
        return False
    try:
        return bcrypt.checkpw(data, stored.encode())
    except ValueError:
        return False


# ---------- tokens ----------
def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def hmac_equal(a, b) -> bool:
    """Constant-time comparison; empty values never match."""
    a, b = str(a or ""), str(b or "")
    return bool(a) and bool(b) and hmac.compare_digest(a.encode(), b.encode())


# ---------- MFA (TOTP) ----------
TOTP_PERIOD = 30


def new_totp_secret() -> str:
    return pyotp.random_base32(length=32)


def totp_uri(secret: str, username: str, issuer: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=issuer[:40] or "Incident Monitor")


def check_totp(secret: str, code: str, last_step: int) -> int | None:
    """Return the matched time step if the code is valid and not reused, else None."""
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(code) != 6:
        return None
    totp = pyotp.TOTP(secret)
    current = int(time.time() // TOTP_PERIOD)
    for step in (current - 1, current, current + 1):
        if step <= last_step:
            continue
        if hmac.compare_digest(totp.at(step * TOTP_PERIOD), code):
            return step
    return None


def new_recovery_codes(n: int = 10) -> tuple[list[str], str]:
    """Return (codes to show once, JSON of their hashes to store)."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    codes = []
    for _ in range(n):
        raw = "".join(secrets.choice(alphabet) for _ in range(10))
        codes.append(f"{raw[:5]}-{raw[5:]}")
    return codes, json.dumps([_recovery_hash(c) for c in codes])


def _recovery_hash(code: str) -> str:
    return hashlib.sha256(code.replace("-", "").strip().upper().encode()).hexdigest()


def use_recovery_code(code: str, stored_json: str) -> str | None:
    """If the code matches an unused one, return the updated JSON (with it removed); else None."""
    try:
        hashes = json.loads(stored_json or "[]")
    except json.JSONDecodeError:
        return None
    h = _recovery_hash(code or "")
    for i, candidate in enumerate(hashes):
        if hmac.compare_digest(candidate, h):
            return json.dumps(hashes[:i] + hashes[i + 1:])
    return None


# ---------- CSV / spreadsheet formula injection ----------
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA_START) else text


def to_csv(header: list[str], rows: list[list]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([csv_safe(h) for h in header])
    for row in rows:
        writer.writerow([csv_safe(v) for v in row])
    return buf.getvalue()


# ---------- files from configurable names ----------
MAX_BRAND_BYTES = 2 * 1024 * 1024


def safe_brand_file(name: str) -> Path | None:
    """Resolve a branding file name to a readable file inside branding/, or None. Never raises."""
    try:
        if not name or not BRAND_FILE.match(name):
            return None
        base = config.BRANDING_DIR.resolve()
        path = (base / name).resolve()
        if path.parent != base or not path.is_file():
            return None
        if path.stat().st_size > MAX_BRAND_BYTES:
            return None
        with path.open("rb"):
            pass
        return path
    except OSError:
        return None
