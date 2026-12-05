"""The one sign-in module. Pages never check passwords or sessions themselves; they ask this module
who is signed in and with which roles.

AUTH_METHOD is "local" (password plus MFA). An SSO method (Microsoft Entra ID) can implement the same
small interface later; accounts already carry external_issuer/external_subject for that.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import timedelta

from app import audit, db, security, settings
from app.util import ago, iso, now, parse_iso

ROLES = ("admin", "viewer")
ABSOLUTE_SESSION_HOURS = 12
SIGN_IN_TTL_MIN = 10  # time allowed between password and MFA steps
IP_FAILURE_LIMIT = 20  # failed sign-ins from one address in 15 minutes before it's throttled
METHOD = "local"


@dataclass
class Principal:
    account_id: int | None
    username: str
    roles: set[str] = field(default_factory=set)
    method: str = METHOD
    guest_network: str | None = None
    has_mfa: bool = False
    session_mfa: bool = False  # this session passed an MFA challenge (required for admin pages)

    @property
    def is_guest(self) -> bool:
        return self.account_id is None

    @property
    def is_admin(self) -> bool:
        return "admin" in self.roles

    def can_view(self) -> bool:
        return self.is_guest or bool(self.roles & {"admin", "viewer"})

    def actor(self, ip: str) -> audit.Actor:
        return audit.Actor(self.account_id, self.username if not self.is_guest else "guest", self.method, ip)


# ---------- accounts (used by the CLI and admin pages) ----------
def find_account(username: str):
    with db.connect("accounts", readonly=True) as conn:
        return conn.execute("SELECT * FROM accounts WHERE username = ?", ((username or "").strip(),)).fetchone()


def get_account(account_id: int):
    with db.connect("accounts", readonly=True) as conn:
        return conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()


def roles_of(account_id: int) -> set[str]:
    with db.connect("accounts", readonly=True) as conn:
        return {r["role"] for r in conn.execute("SELECT role FROM roles WHERE account_id = ?", (account_id,))}


def has_mfa(account_id: int) -> bool:
    with db.connect("accounts", readonly=True) as conn:
        return conn.execute("SELECT 1 FROM mfa WHERE account_id = ?", (account_id,)).fetchone() is not None


def list_accounts() -> list[dict]:
    with db.connect("accounts", readonly=True) as conn:
        rows = conn.execute("SELECT id, username, email, display_name, disabled, locked_until, created_at"
                            " FROM accounts ORDER BY username").fetchall()
        out = []
        for r in rows:
            roles = [x["role"] for x in conn.execute("SELECT role FROM roles WHERE account_id = ? ORDER BY role", (r["id"],))]
            mfa = conn.execute("SELECT 1 FROM mfa WHERE account_id = ?", (r["id"],)).fetchone() is not None
            out.append({**dict(r), "roles": roles, "mfa": mfa})
        return out


def create_account(username: str, password: str, roles: list[str], email: str, actor: audit.Actor) -> int:
    username = (username or "").strip()
    if not (1 <= len(username) <= 64) or not all(c.isalnum() or c in "._-@" for c in username):
        raise ValueError("User names are 1 to 64 letters, digits, dots, dashes, underscores or @.")
    bad = [r for r in roles if r not in ROLES]
    if bad:
        raise ValueError(f"Unknown role: {', '.join(bad)}. Roles are: {', '.join(ROLES)}.")
    pw_hash = security.hash_password(password)
    with db.connect("accounts") as conn:
        try:
            cur = conn.execute("INSERT INTO accounts (username, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                               (username, (email or "").strip()[:200], pw_hash, iso()))
        except Exception as exc:
            raise ValueError("That user name is already taken.") from exc
        account_id = cur.lastrowid
        for role in sorted(set(roles)):
            conn.execute("INSERT INTO roles (account_id, role) VALUES (?, ?)", (account_id, role))
    audit.record("account.create", actor, account=username, account_id=account_id, roles=sorted(set(roles)))
    return account_id


def set_password(account_id: int, password: str, actor: audit.Actor) -> None:
    pw_hash = security.hash_password(password)
    with db.connect("accounts") as conn:
        conn.execute("UPDATE accounts SET password_hash = ?, failed_count = 0, locked_until = NULL WHERE id = ?",
                     (pw_hash, account_id))
        conn.execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))
    audit.record("account.password", actor, account_id=account_id)


def set_roles(account_id: int, roles: list[str], actor: audit.Actor) -> None:
    bad = [r for r in roles if r not in ROLES]
    if bad:
        raise ValueError(f"Unknown role: {', '.join(bad)}.")
    old = sorted(roles_of(account_id))
    with db.connect("accounts") as conn:
        conn.execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))  # new roles need a fresh sign-in
        conn.execute("DELETE FROM roles WHERE account_id = ?", (account_id,))
        for role in sorted(set(roles)):
            conn.execute("INSERT INTO roles (account_id, role) VALUES (?, ?)", (account_id, role))
    audit.record("account.roles", actor, account_id=account_id, old=old, new=sorted(set(roles)))


def set_disabled(account_id: int, disabled: bool, actor: audit.Actor) -> None:
    with db.connect("accounts") as conn:
        conn.execute("UPDATE accounts SET disabled = ? WHERE id = ?", (int(disabled), account_id))
        if disabled:
            conn.execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))
    audit.record("account.disable" if disabled else "account.enable", actor, account_id=account_id)


def unlock(account_id: int, actor: audit.Actor) -> None:
    with db.connect("accounts") as conn:
        conn.execute("UPDATE accounts SET failed_count = 0, locked_until = NULL WHERE id = ?", (account_id,))
    audit.record("account.unlock", actor, account_id=account_id)


def remove_account(account_id: int, actor: audit.Actor) -> None:
    with db.connect("accounts") as conn:
        conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
    audit.record("account.remove", actor, account_id=account_id)


def reset_mfa(account_id: int, actor: audit.Actor) -> None:
    with db.connect("accounts") as conn:
        conn.execute("DELETE FROM mfa WHERE account_id = ?", (account_id,))
        conn.execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))
    audit.record("mfa.reset", actor, account_id=account_id)


# ---------- sign-in ----------
def _log_attempt(username: str, ip: str, result: str) -> None:
    with db.connect("accounts") as conn:
        conn.execute("INSERT INTO sign_in_attempts (at, username, ip, result, method) VALUES (?, ?, ?, ?, ?)",
                     (iso(), username[:64], ip, result, METHOD))


def ip_throttled(ip: str) -> bool:
    with db.connect("accounts", readonly=True) as conn:
        n = conn.execute("SELECT COUNT(*) FROM sign_in_attempts WHERE ip = ? AND at > ? AND result != 'ok'",
                         (ip, ago(minutes=15))).fetchone()[0]
    return n >= IP_FAILURE_LIMIT


def _register_failure(account_id: int) -> None:
    limit = settings.get("lockout_attempts")
    minutes = settings.get("lockout_min")
    with db.connect("accounts") as conn:
        conn.execute("UPDATE accounts SET failed_count = failed_count + 1 WHERE id = ?", (account_id,))
        row = conn.execute("SELECT failed_count FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if row and row["failed_count"] >= limit:
            conn.execute("UPDATE accounts SET failed_count = 0, locked_until = ? WHERE id = ?",
                         (iso(now() + timedelta(minutes=minutes)), account_id))


def _is_locked(account) -> bool:
    until = parse_iso(account["locked_until"])
    return bool(until and until > now())


def check_password_step(username: str, password: str, ip: str) -> tuple[str, int | None]:
    """Return (result, account_id). result: ok, failed or throttled. Callers show one generic message."""
    username = (username or "").strip()[:64]
    if ip_throttled(ip):
        security.check_password(password, None)
        _log_attempt(username, ip, "throttled")
        return "throttled", None
    account = find_account(username) if username else None
    ok = security.check_password(password, account["password_hash"] if account else None)
    if account is None:
        _log_attempt(username, ip, "unknown_user")
        return "failed", None
    if account["disabled"]:
        _log_attempt(username, ip, "disabled")
        return "failed", None
    if _is_locked(account):
        _log_attempt(username, ip, "locked")
        return "failed", None
    if not ok:
        _register_failure(account["id"])
        _log_attempt(username, ip, "bad_password")
        return "failed", None
    with db.connect("accounts") as conn:
        conn.execute("UPDATE accounts SET failed_count = 0 WHERE id = ?", (account["id"],))
    _log_attempt(username, ip, "password_ok")
    return "ok", account["id"]


def check_mfa_code(account_id: int, code: str, ip: str, allow_recovery: bool = True) -> bool:
    """TOTP code (or, at sign-in, a one-time recovery code). Failures count toward lockout."""
    account = get_account(account_id)
    if account is None or account["disabled"] or _is_locked(account):
        return False
    with db.connect("accounts") as conn:
        conn.execute("BEGIN IMMEDIATE")  # one checker at a time, so a code can't be used twice in parallel
        row = conn.execute("SELECT * FROM mfa WHERE account_id = ?", (account_id,)).fetchone()
        if row:
            step = security.check_totp(row["secret"], code, row["last_step"])
            if step is not None:
                conn.execute("UPDATE mfa SET last_step = ? WHERE account_id = ?", (step, account_id))
                conn.execute("UPDATE accounts SET failed_count = 0 WHERE id = ?", (account_id,))
                return True
            if allow_recovery:
                updated = security.use_recovery_code(code, row["recovery_hashes"])
                if updated is not None:
                    conn.execute("UPDATE mfa SET recovery_hashes = ? WHERE account_id = ?", (updated, account_id))
                    conn.execute("UPDATE accounts SET failed_count = 0 WHERE id = ?", (account_id,))
                    audit.record("mfa.recovery_code_used", audit.Actor(account_id, account["username"], METHOD, ip),
                                 remaining=len(json.loads(updated)))
                    return True
    _register_failure(account_id)
    _log_attempt(account["username"], ip, "bad_mfa")
    return False


def save_mfa(account_id: int, secret: str, recovery_json: str, actor: audit.Actor) -> None:
    with db.connect("accounts") as conn:
        conn.execute("INSERT INTO mfa (account_id, method, secret, last_step, recovery_hashes, created_at)"
                     " VALUES (?, 'totp', ?, 0, ?, ?) ON CONFLICT(account_id) DO UPDATE SET secret = excluded.secret,"
                     " last_step = 0, recovery_hashes = excluded.recovery_hashes, created_at = excluded.created_at",
                     (account_id, secret, recovery_json, iso()))
    audit.record("mfa.enrol", actor, account_id=account_id, method="totp")


# ---------- sessions ----------
def create_session(account_id: int, stage: str, mfa: bool = False) -> tuple[str, str]:
    """mfa=True only right after the person passed an MFA challenge or finished enrolling with a fresh code."""
    token, csrf = security.new_token(), security.new_token()
    with db.connect("accounts") as conn:
        conn.execute("INSERT INTO sessions (token_hash, account_id, stage, csrf, method, mfa, created_at, last_seen)"
                     " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (security.token_hash(token), account_id, stage, csrf, METHOD, int(mfa), iso(), iso()))
    return token, csrf


def load_session(token: str | None, touch: bool = True):
    """Return the session row if valid; expired sessions are deleted. touch=False (the map's background polling)
    doesn't count as activity, so an unattended screen still times out."""
    if not token or len(token) > 100:
        return None
    th = security.token_hash(token)
    with db.connect("accounts") as conn:
        row = conn.execute("SELECT * FROM sessions WHERE token_hash = ?", (th,)).fetchone()
        if not row:
            return None
        created, seen = parse_iso(row["created_at"]), parse_iso(row["last_seen"])
        idle = SIGN_IN_TTL_MIN if row["stage"] != "full" else settings.get("session_idle_min")
        expired = (now() - seen > timedelta(minutes=idle)
                   or now() - created > timedelta(hours=ABSOLUTE_SESSION_HOURS))
        account = conn.execute("SELECT disabled FROM accounts WHERE id = ?", (row["account_id"],)).fetchone()
        if expired or account is None or account["disabled"]:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (th,))
            return None
        if touch:
            conn.execute("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (iso(), th))
        return row


def set_pending_secret(token: str, secret: str | None) -> None:
    with db.connect("accounts") as conn:
        conn.execute("UPDATE sessions SET pending_secret = ? WHERE token_hash = ?", (secret, security.token_hash(token)))


def end_session(token: str | None) -> None:
    if token:
        with db.connect("accounts") as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (security.token_hash(token),))


def principal_for_session(row) -> Principal | None:
    if row is None or row["stage"] != "full":
        return None
    account = get_account(row["account_id"])
    if account is None:
        return None
    return Principal(account["id"], account["username"], roles_of(account["id"]), row["method"],
                     has_mfa=has_mfa(account["id"]), session_mfa=bool(row["mfa"]))


def purge_sessions() -> None:
    with db.connect("accounts") as conn:
        conn.execute("DELETE FROM sessions WHERE created_at < ?", (ago(hours=ABSOLUTE_SESSION_HOURS),))
