"""Tamper-evident audit log. Each entry is signed (HMAC-SHA256, key outside data/) over the previous entry's
signature, so any edit, insertion or deletion in the middle breaks the chain. Deleting the newest entries is
detected by comparing with a "latest hash" you recorded earlier. Never put secrets in details."""
from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass

from app import config, db
from app.util import ago, iso

GENESIS = "0" * 64


@dataclass
class Actor:
    account_id: int | None
    label: str  # username, "guest", "cli" or "system"
    method: str  # local, cli, system
    ip: str = ""


SYSTEM = Actor(None, "system", "system")


_KEY: bytes | None = None


class AuditKeyMissing(RuntimeError):
    pass


def _key() -> bytes:
    """The signing key lives outside data/ (a Docker secret), so someone who can only write the database
    can't forge or re-chain entries."""
    global _KEY
    if _KEY is None:
        try:
            key = config.AUDIT_KEY_FILE.read_bytes().strip()
        except OSError as exc:
            raise AuditKeyMissing(f"Audit key not readable at {config.AUDIT_KEY_FILE}. Run: bash setup.sh") from exc
        if len(key) < 32:
            raise AuditKeyMissing("Audit key is too short. Run: bash setup.sh")
        _KEY = key
    return _KEY


def _digest(prev: str, at: str, account_id, actor: str, method: str, ip: str, action: str, details: str) -> str:
    body = json.dumps([prev, at, account_id, actor, method, ip, action, details], separators=(",", ":"))
    return hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()


def record(action: str, actor: Actor, **details) -> None:
    text = json.dumps(details, sort_keys=True, default=str)
    at = iso()
    with db.connect("accounts") as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
        if row:
            prev = row["hash"]
        else:
            anchor = conn.execute("SELECT last_purged_hash FROM audit_anchor WHERE id = 1").fetchone()
            prev = anchor["last_purged_hash"] if anchor else GENESIS
        digest = _digest(prev, at, actor.account_id, actor.label, actor.method, actor.ip, action, text)
        conn.execute(
            "INSERT INTO audit_log (at, account_id, actor, method, ip, action, details, prev_hash, hash)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (at, actor.account_id, actor.label, actor.method, actor.ip, action, text, prev, digest),
        )


def verify() -> tuple[bool, str, int]:
    """Return (ok, message, entries checked)."""
    with db.connect("accounts", readonly=True) as conn:
        anchor = conn.execute("SELECT last_purged_seq, last_purged_hash FROM audit_anchor WHERE id = 1").fetchone()
        prev = anchor["last_purged_hash"] if anchor else GENESIS
        expected_seq = (anchor["last_purged_seq"] + 1) if anchor else None
        count = 0
        for r in conn.execute("SELECT * FROM audit_log ORDER BY seq"):
            if expected_seq is not None and r["seq"] != expected_seq:
                return False, f"Entry {expected_seq} is missing (next found is {r['seq']}).", count
            if r["prev_hash"] != prev:
                return False, f"Entry {r['seq']} does not follow the entry before it.", count
            digest = _digest(prev, r["at"], r["account_id"], r["actor"], r["method"], r["ip"], r["action"], r["details"])
            if digest != r["hash"]:
                return False, f"Entry {r['seq']} has been changed since it was written.", count
            prev = r["hash"]
            expected_seq = r["seq"] + 1
            count += 1
    return True, f"All {count} entries check out. Latest hash: {prev}", count


def latest(limit: int = 200) -> list:
    with db.connect("accounts", readonly=True) as conn:
        return conn.execute("SELECT * FROM audit_log ORDER BY seq DESC LIMIT ?", (int(limit),)).fetchall()


def purge(retention_days: int) -> int:
    """Delete entries older than the retention period, keeping an anchor so the chain still verifies."""
    cutoff = ago(days=retention_days)
    with db.connect("accounts") as conn:
        conn.execute("BEGIN IMMEDIATE")
        last = conn.execute(
            "SELECT seq, hash FROM audit_log WHERE at < ? ORDER BY seq DESC LIMIT 1", (cutoff,)
        ).fetchone()
        if not last:
            return 0
        n = conn.execute("DELETE FROM audit_log WHERE seq <= ?", (last["seq"],)).rowcount
        conn.execute(
            "INSERT INTO audit_anchor (id, last_purged_seq, last_purged_hash) VALUES (1, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET last_purged_seq = excluded.last_purged_seq,"
            " last_purged_hash = excluded.last_purged_hash",
            (last["seq"], last["hash"]),
        )
        conn.execute("DELETE FROM sign_in_attempts WHERE at < ?", (cutoff,))
        return n
