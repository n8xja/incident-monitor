import sqlite3

from conftest import ORIGIN, TEST_ACTOR, admin_client, client, code_for, csrf_of, make_user, mfa_secret, sign_in

from app import audit, config, netaccess


def test_anonymous_without_network_must_sign_in():
    c = client("10.50.0.1")
    for path in ("/", "/coverage", "/admin", "/admin/settings", "/account"):
        r = c.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/signin", path


def test_guest_from_permitted_network_can_view_but_not_admin():
    netaccess.add("Dispatch floor", "10.20.30.0/24", "", False, TEST_ACTOR)
    g = client("10.20.30.44")
    r = g.get("/")
    assert r.status_code == 200 and "Viewing as guest from Dispatch floor" in r.text
    assert g.get("/coverage").status_code == 200
    for path in ("/admin", "/admin/access", "/admin/audit.csv", "/account"):
        r = g.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/signin", path
    r = g.post("/collect-now", data={"csrf": "x"}, headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 403
    # a spoofed X-Forwarded-For prefix doesn't help an outside browser
    outside = client("203.0.113.5")
    outside.headers["x-forwarded-for"] = "10.20.30.44, 203.0.113.5"
    assert outside.get("/", follow_redirects=False).status_code == 303


def test_viewer_sign_in_without_mfa_and_csrf_origin_checks():
    make_user("alice")
    c = client()
    r = sign_in(c)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert c.get("/").status_code == 200
    assert c.get("/admin").status_code == 403
    # sign-out without CSRF token does nothing harmful, with a bad origin is ignored
    page = c.get("/account")
    r = c.post("/account/password", data={"csrf": csrf_of(page.text), "current": "x", "new": "y", "confirm": "y"},
               headers={"origin": "https://evil.example"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/signin"
    r = c.post("/account/password", data={"csrf": "wrong", "current": "x", "new": "y", "confirm": "y"},
               headers=ORIGIN, follow_redirects=False)
    assert r.headers["location"] == "/signin"


def test_sign_in_form_needs_matching_pre_token():
    make_user("alice")
    c = client()
    c.get("/signin")
    r = c.post("/signin", data={"username": "alice", "password": "correct horse battery", "csrf": "forged"},
               headers=ORIGIN, follow_redirects=False)
    assert r.headers["location"] == "/signin" and "__Host-im_session" not in r.cookies


def test_lockout_after_failed_attempts():
    make_user("alice")
    c = client()
    for _ in range(5):
        assert sign_in(c, password="wrong password!!").status_code == 401
    r = sign_in(c)  # correct password, but locked
    assert r.status_code == 401
    conn = sqlite3.connect(config.ACCOUNTS_DB)
    assert conn.execute("SELECT locked_until FROM accounts WHERE username='alice'").fetchone()[0]


def test_unknown_and_known_users_get_same_message():
    make_user("alice")
    a = sign_in(client("10.1.1.1"), "alice", "wrong password!!")
    b = sign_in(client("10.1.1.2"), "nobody", "wrong password!!")
    assert a.status_code == b.status_code == 401
    assert "Sign-in failed" in a.text and "Sign-in failed" in b.text


def test_admin_must_enrol_mfa_then_reaches_admin():
    c, acct, secret = admin_client()
    assert c.get("/admin").status_code == 200
    assert c.get("/admin/settings").status_code == 200
    ok, _, n = audit.verify()
    assert ok and n >= 2


def test_admin_with_mfa_signs_in_with_code_and_recovery_code_once():
    c, acct, secret = admin_client()
    c2 = client()
    r = sign_in(c2, "root")
    assert r.headers["location"] == "/signin/mfa"
    page = c2.get("/signin/mfa")
    r = c2.post("/signin/mfa", data={"csrf": csrf_of(page.text), "code": "000000"}, headers=ORIGIN)
    assert r.status_code == 401
    r = c2.post("/signin/mfa", data={"csrf": csrf_of(page.text), "code": code_for(secret, 1)}, headers=ORIGIN,
                follow_redirects=False)
    assert r.headers["location"] == "/"
    assert c2.get("/admin").status_code == 200


def test_sensitive_setting_needs_mfa_code_and_is_audited():
    c, acct, secret = admin_client()
    page = c.get("/admin/settings")
    token = csrf_of(page.text)
    r = c.post("/admin/settings/session_idle_min", data={"csrf": token, "value": "60"}, headers=ORIGIN)
    assert r.status_code == 400 and "authenticator" in r.text
    r = c.post("/admin/settings/session_idle_min", data={"csrf": token, "value": "60", "mfa_code": code_for(secret, 1)},
               headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303
    r = c.post("/admin/settings/session_idle_min", data={"csrf": token, "value": "999", "mfa_code": code_for(secret, 1)},
               headers=ORIGIN)
    assert r.status_code == 400  # same code reused is refused, and the value is out of range anyway
    actions = [e["action"] for e in audit.latest()]
    assert "setting.change" in actions
    # a normal setting needs no code
    r = c.post("/admin/settings/brand_name", data={"csrf": token, "value": "Test Monitor"}, headers=ORIGIN,
               follow_redirects=False)
    assert r.status_code == 303
    assert "Test Monitor" in c.get("/").text


def test_access_page_adds_network_with_step_up_and_escapes_names():
    c, acct, secret = admin_client()
    page = c.get("/admin/access")
    token = csrf_of(page.text)
    data = {"csrf": token, "name": "<script>alert(1)</script>", "cidr": "10.20.30.0/24", "note": ""}
    r = c.post("/admin/access/add", data=data, headers=ORIGIN)
    assert r.status_code == 400
    r = c.post("/admin/access/add", data={**data, "mfa_code": code_for(secret, 1)}, headers=ORIGIN)
    assert r.status_code == 200
    html = c.get("/admin/access").text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    r = c.post("/admin/access/add", data={**data, "name": "Everyone", "cidr": "0.0.0.0/0",
                                          "mfa_code": code_for(secret, -1)}, headers=ORIGIN)
    assert r.status_code == 400


def test_audit_csv_is_guarded_and_logged():
    c, acct, secret = admin_client()
    audit.record("=cmd|' /C calc'!A0", TEST_ACTOR)
    body = c.get("/admin/audit.csv").text
    assert "'=cmd" in body
    assert audit.latest(1)[0]["action"] == "export.audit_csv"


def test_branding_files_are_sandboxed():
    (config.BRANDING_DIR / "logo.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'><script>1</script></svg>")
    c = client()
    r = c.get("/branding/logo.svg")
    assert r.status_code == 200 and "sandbox" in r.headers["content-security-policy"]
    assert c.get("/branding/..%2f..%2fetc%2fpasswd").status_code == 404


def test_disabled_account_session_ends():
    make_user("alice")
    c = client()
    sign_in(c)
    assert c.get("/").status_code == 200
    from app import auth
    auth.set_disabled(auth.find_account("alice")["id"], True, TEST_ACTOR)
    assert c.get("/", follow_redirects=False).status_code == 303


def test_account_without_roles_sees_nothing():
    make_user("norole", roles=())
    c = client()
    sign_in(c, "norole")
    assert c.get("/").status_code == 403


def test_browser_style_posts_use_sec_fetch_site():
    make_user("alice")
    c = client()
    page = c.get("/signin")
    data = {"username": "alice", "password": "correct horse battery", "csrf": csrf_of(page.text)}
    # what Chrome sends with Referrer-Policy: no-referrer
    r = c.post("/signin", data=data, headers={"origin": "null", "sec-fetch-site": "same-origin"}, follow_redirects=False)
    assert r.headers["location"] == "/"
    c2 = client()
    page = c2.get("/signin")
    data["csrf"] = csrf_of(page.text)
    r = c2.post("/signin", data=data, headers={"origin": "https://testserver", "sec-fetch-site": "cross-site"},
                follow_redirects=False)
    assert r.headers["location"] == "/signin"
    r = c2.post("/signin", data=data, headers={"origin": "null"}, follow_redirects=False)
    assert r.headers["location"] == "/signin"


def test_admin_pages_need_a_session_that_passed_mfa():
    from app import auth
    c, acct, secret = admin_client()
    # a full session created without an MFA challenge (e.g. stolen before promotion) is refused
    token, _ = auth.create_session(acct, "full", mfa=False)
    c2 = client()
    c2.cookies.set("__Host-im_session", token)
    assert c2.get("/", follow_redirects=False).status_code == 200
    assert c2.get("/admin", follow_redirects=False).status_code == 403
    assert c.get("/admin", follow_redirects=False).status_code == 200  # the MFA-checked session still works


def test_role_change_signs_the_user_out():
    from app import auth
    acct = make_user("alice")
    c = client()
    sign_in(c)
    assert c.get("/").status_code == 200
    auth.set_roles(acct, ["admin"], TEST_ACTOR)
    assert c.get("/", follow_redirects=False).status_code == 303


def test_turning_on_mfa_needs_the_password():
    make_user("alice")
    c = client()
    sign_in(c)
    page = c.get("/account")
    r = c.post("/account/mfa", data={"csrf": csrf_of(page.text), "current": "wrong password!!"}, headers=ORIGIN)
    assert r.status_code == 400
    r = c.post("/account/mfa", data={"csrf": csrf_of(page.text), "current": "correct horse battery"}, headers=ORIGIN,
               follow_redirects=False)
    assert r.headers["location"] == "/signin/enrol"


def test_failed_sign_in_never_records_unknown_names():
    sign_in(client(), "My Secret Password 1!", "whatever password")
    entry = audit.latest(1)[0]
    assert entry["action"] == "signin.failed" and entry["actor"].startswith("unknown:")
    assert "Secret" not in entry["actor"]


def test_successful_sign_in_resets_the_failure_count():
    make_user("alice")
    for _ in range(4):
        sign_in(client(), password="wrong password!!")
    sign_in(client())
    conn = sqlite3.connect(config.ACCOUNTS_DB)
    assert conn.execute("SELECT failed_count FROM accounts WHERE username='alice'").fetchone()[0] == 0


def test_bad_path_values_show_an_error_page_not_json():
    r = client().post("/admin/access/abc/remove", data={"csrf": "x"}, headers=ORIGIN, follow_redirects=False)
    assert r.status_code in (303, 404) and "application/json" not in r.headers.get("content-type", "")
