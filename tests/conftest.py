import os
import re
import sqlite3
import tempfile
import time

import pyotp
import pytest

_tmp = tempfile.mkdtemp(prefix="im-test-")
os.environ["IM_DATA_DIR"] = os.path.join(_tmp, "data")
os.environ["IM_BRANDING_DIR"] = os.path.join(_tmp, "branding")
os.makedirs(os.environ["IM_BRANDING_DIR"], exist_ok=True)
os.environ["IM_AUDIT_KEY_FILE"] = os.path.join(_tmp, "audit_key")
with open(os.environ["IM_AUDIT_KEY_FILE"], "w") as fh:
    fh.write("test-only-key-" + "x" * 40)

from fastapi.testclient import TestClient  # noqa: E402

from app import auth, config, db  # noqa: E402
from app.audit import Actor  # noqa: E402
from app.web.main import app  # noqa: E402

TEST_ACTOR = Actor(None, "test", "cli", "server")
ORIGIN = {"origin": "https://testserver"}


@pytest.fixture(autouse=True)
def fresh_db():
    for p in (config.CONFIG_DB, config.ACCOUNTS_DB, config.INCIDENTS_DB):
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(str(p) + suffix)
            except FileNotFoundError:
                pass
    db.init_web_databases()
    db.init_incidents_database()
    with TestClient(app):  # runs startup (snapshot, folders) once per test
        pass
    yield


def client(ip="10.99.0.1"):
    """A browser reached through nginx: peer is the proxy (172.18.0.2), real address in X-Forwarded-For."""
    c = TestClient(app, base_url="https://testserver", client=("172.18.0.2", 50000))
    c.headers.update({"x-forwarded-for": ip, "x-real-ip": ip})
    return c


def csrf_of(html: str) -> str:
    m = re.search(r'name="csrf" value="([^"]+)"', html)
    return m.group(1) if m else ""


def make_user(name="alice", roles=("viewer",), password="correct horse battery"):
    return auth.create_account(name, password, list(roles), "", TEST_ACTOR)


def code_for(secret: str, offset_steps: int = 0) -> str:
    return pyotp.TOTP(secret).at(time.time() + 30 * offset_steps)


def pending_secret() -> str:
    conn = sqlite3.connect(config.ACCOUNTS_DB)
    row = conn.execute("SELECT pending_secret FROM sessions WHERE stage='enrol' ORDER BY created_at DESC").fetchone()
    conn.close()
    return row[0]


def mfa_secret(account_id: int) -> str:
    conn = sqlite3.connect(config.ACCOUNTS_DB)
    row = conn.execute("SELECT secret FROM mfa WHERE account_id=?", (account_id,)).fetchone()
    conn.close()
    return row[0]


def sign_in(c, name="alice", password="correct horse battery"):  # noqa: D401
    page = c.get("/signin")
    return c.post("/signin", data={"username": name, "password": password, "csrf": csrf_of(page.text)},
                  headers=ORIGIN, follow_redirects=False)


def admin_client(name="root"):
    """An admin signed in with MFA enrolled. Returns (client, account_id, secret)."""
    acct = make_user(name, roles=("admin",))
    c = client()
    r = sign_in(c, name)
    assert r.headers["location"] == "/signin/enrol"
    page = c.get("/signin/enrol")
    secret = pending_secret()
    r = c.post("/signin/enrol", data={"csrf": csrf_of(page.text), "code": code_for(secret)}, headers=ORIGIN)
    assert "Save your recovery codes" in r.text
    return c, acct, secret
