import json
import sqlite3

import pytest
from conftest import TEST_ACTOR

from app import audit, config, netaccess, security, settings
from app.settings_schema import BY_KEY


def test_settings_validation_and_floors():
    assert BY_KEY["session_idle_min"].validate("30") == 30
    for bad in ("4", "241", "abc"):
        with pytest.raises(ValueError):
            BY_KEY["session_idle_min"].validate(bad)
    with pytest.raises(ValueError):
        BY_KEY["brand_color"].validate("red")
    with pytest.raises(ValueError):
        BY_KEY["brand_name"].validate("line\nbreak")
    with pytest.raises(ValueError):
        BY_KEY["map_tile_url"].validate("http://tiles.example/{z}/{x}/{y}.png")
    with pytest.raises(ValueError):
        BY_KEY["brand_logo"].validate("../../etc/passwd")
    assert BY_KEY["trusted_proxies"].validate("10.0.0.1, 192.168.1.16/28") == "10.0.0.1/32, 192.168.1.16/28"


def test_settings_only_changes_are_stored():
    settings.change("refresh_seconds", "120", TEST_ACTOR)
    assert settings.get("refresh_seconds") == 120
    settings.change("refresh_seconds", "60", TEST_ACTOR)  # back to default removes the row
    conn = sqlite3.connect(config.CONFIG_DB)
    assert conn.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 0


def test_invalid_stored_value_falls_back_and_is_flagged():
    conn = sqlite3.connect(config.CONFIG_DB)
    conn.execute("INSERT INTO settings VALUES ('lockout_attempts', ?, NULL, '2026-01-01')", (json.dumps(99),))
    conn.commit()
    assert settings.get("lockout_attempts") == 5
    assert settings.invalid_stored() == ["lockout_attempts"]


def test_cidr_rules():
    for bad in ("0.0.0.0/0", "::/0", "10.0.0.0/7", "not-a-network"):
        with pytest.raises(ValueError):
            netaccess.check_cidr(bad)
    assert not netaccess.check_cidr("10.20.30.0/24").public
    assert netaccess.check_cidr("8.8.8.0/24").public
    with pytest.raises(ValueError):
        netaccess.add("Public", "8.8.8.0/24", "", False, TEST_ACTOR)
    netaccess.add("Floor", "10.20.30.7/24", "", False, TEST_ACTOR)
    assert netaccess.list_networks()[0]["cidr"] == "10.20.30.0/24"
    assert netaccess.check_cidr("10.20.0.0/16").warnings


def test_client_ip_cannot_be_spoofed():
    h = {"x-forwarded-for": "10.20.30.5, 203.0.113.9"}  # browser forged the left entry; nginx appended the right
    assert netaccess.client_ip("172.18.0.2", h) == "203.0.113.9"
    # a peer that isn't private (not our proxy) is never trusted for headers
    assert netaccess.client_ip("198.51.100.4", {"x-forwarded-for": "10.20.30.5"}) == "198.51.100.4"
    assert netaccess.client_ip("172.18.0.2", {"x-forwarded-for": "garbage"}) == ""
    settings.change("trusted_proxies", "10.0.0.5", TEST_ACTOR)
    assert netaccess.client_ip("172.18.0.2", {"x-forwarded-for": "1.2.3.4, 10.20.30.5, 10.0.0.5"}) == "10.20.30.5"


def test_guest_network_lookup():
    netaccess.add("Floor", "10.20.30.0/24", "", False, TEST_ACTOR)
    assert netaccess.guest_network_for("10.20.30.9") == "Floor"
    assert netaccess.guest_network_for("10.20.31.9") is None
    assert netaccess.guest_network_for("") is None
    netaccess.disable_all(TEST_ACTOR)
    assert netaccess.guest_network_for("10.20.30.9") is None


def test_audit_chain_detects_tampering_and_survives_purge():
    for i in range(5):
        audit.record("test.event", TEST_ACTOR, n=i)
    assert audit.verify()[0]
    conn = sqlite3.connect(config.ACCOUNTS_DB)
    conn.execute("UPDATE audit_log SET details = '{\"n\": 99}' WHERE seq = 3")
    conn.commit()
    ok, msg, _ = audit.verify()
    assert not ok and "3" in msg
    conn.execute("UPDATE audit_log SET details = '{\"n\": 2}' WHERE seq = 3")
    conn.execute("UPDATE audit_log SET at = '2000-01-01T00:00:00+00:00' WHERE seq <= 2")
    conn.commit()
    # rewrite hashes of the backdated rows is impossible for an attacker without breaking the chain; here we
    # simply check purge keeps an anchor so the remainder still verifies after deletion of the first rows
    conn.execute("DELETE FROM audit_log")
    conn.commit()
    for i in range(4):
        audit.record("test.event", TEST_ACTOR, n=i)
    conn.execute("UPDATE audit_log SET at = '2000-01-01T00:00:00+00:00' WHERE seq IN (SELECT seq FROM audit_log ORDER BY seq LIMIT 2)")
    conn.commit()
    conn.close()
    # timestamps are inside the hash, so backdating breaks verification; purge then removes those rows
    assert not audit.verify()[0]
    assert audit.purge(90) == 2
    ok, msg, n = audit.verify()
    assert ok and n == 2, msg


def test_csv_guard():
    assert security.csv_safe("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    for s in ("+1", "-1", "@x", "\tx", "\rx"):
        assert security.csv_safe(s).startswith("'")
    assert security.csv_safe("plain") == "plain"


def test_brand_file_helper(tmp_path):
    (config.BRANDING_DIR / "logo.png").write_bytes(b"\x89PNG")
    assert security.safe_brand_file("logo.png")
    for bad in ("../logo.png", "/etc/passwd", "logo.exe", "", "missing.png", "..%2flogo.png"):
        assert security.safe_brand_file(bad) is None


def test_passwords_and_recovery_codes():
    with pytest.raises(ValueError):
        security.hash_password("short")
    with pytest.raises(ValueError):
        security.hash_password("x" * 73)
    h = security.hash_password("a perfectly fine password")
    assert security.check_password("a perfectly fine password", h)
    assert not security.check_password("wrong password here", h)
    assert not security.check_password("anything at all here", None)
    codes, stored = security.new_recovery_codes()
    updated = security.use_recovery_code(codes[0].lower(), stored)
    assert updated is not None and len(json.loads(updated)) == 9
    assert security.use_recovery_code(codes[0], updated) is None  # single use


def test_totp_replay_is_refused():
    secret = security.new_totp_secret()
    import pyotp, time
    code = pyotp.TOTP(secret).now()
    step = security.check_totp(secret, code, 0)
    assert step is not None
    assert security.check_totp(secret, code, step) is None


def test_customizing_md_matches_the_settings_catalogue():
    from pathlib import Path
    import importlib.util
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("gen", root / "tools" / "gen_customizing.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    assert (root / "CUSTOMIZING.md").read_text(encoding="utf-8") == gen.build(), \
        "Run: python tools/gen_customizing.py"


def test_trusted_proxies_are_narrow_and_never_guest_networks():
    with pytest.raises(ValueError):
        BY_KEY["trusted_proxies"].validate("10.0.0.0/8")
    with pytest.raises(ValueError):
        BY_KEY["trusted_proxies"].validate("0.0.0.0/0")
    netaccess.add("Floor", "10.20.30.0/24", "", False, TEST_ACTOR)
    with pytest.raises(ValueError):
        netaccess.check_trusted_against_guests("10.20.30.1/32")
    settings.change("trusted_proxies", "10.0.0.5", TEST_ACTOR)
    with pytest.raises(ValueError):
        netaccess.add("Proxy net", "10.0.0.0/24", "", False, TEST_ACTOR)
    # if every hop claims to be a trusted proxy, the browser's address is unknown
    assert netaccess.client_ip("172.18.0.2", {"x-forwarded-for": "10.0.0.5"}) == ""


def test_collector_snapshot_follows_settings_and_ignores_bad_values():
    settings.change("incident_retention_days", "14", TEST_ACTOR)
    assert settings.snapshot_values()["incident_retention_days"] == 14
    config.COLLECTOR_SNAPSHOT.write_text('{"settings": {"incident_retention_days": 9999, "lockout_attempts": "x"}}')
    vals = settings.snapshot_values()
    assert vals["incident_retention_days"] == 7 and vals["lockout_attempts"] == 5


def test_audit_chain_cannot_be_rebuilt_without_the_key():
    import hashlib
    for i in range(3):
        audit.record("test.event", TEST_ACTOR, n=i)
    conn = sqlite3.connect(config.ACCOUNTS_DB)
    conn.row_factory = sqlite3.Row
    prev = audit.GENESIS
    # an attacker edits an entry and re-chains with plain SHA-256 (no key)
    conn.execute("UPDATE audit_log SET details = '{\"n\": 42}' WHERE seq = 2")
    for r in conn.execute("SELECT * FROM audit_log ORDER BY seq").fetchall():
        body = json.dumps([prev, r["at"], r["account_id"], r["actor"], r["method"], r["ip"], r["action"], r["details"]],
                          separators=(",", ":"))
        h = hashlib.sha256(body.encode()).hexdigest()
        conn.execute("UPDATE audit_log SET prev_hash = ?, hash = ? WHERE seq = ?", (prev, h, r["seq"]))
        prev = h
    conn.commit()
    assert not audit.verify()[0]


def test_account_ids_are_never_reused():
    from app import auth
    a = auth.create_account("first", "a long enough pass", ["viewer"], "", TEST_ACTOR)
    b = auth.create_account("second", "a long enough pass", ["viewer"], "", TEST_ACTOR)
    auth.remove_account(b, TEST_ACTOR)
    c = auth.create_account("third", "a long enough pass", ["viewer"], "", TEST_ACTOR)
    assert c > b > a
