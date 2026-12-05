"""Web app. Reads incidents, manages accounts, settings and guest networks. Never fetches outside data."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import segno
from fastapi import Depends, FastAPI, Form, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app import audit, auth, config, db, incidents, netaccess, security, settings  # noqa: E402
from app import sources as sources_mod  # noqa: E402
from app.collector import places  # noqa: E402
from app.collector.classify import TYPE_LABEL, TYPES  # noqa: E402
from app.settings_schema import BY_KEY, GROUPS  # noqa: E402
from app.util import parse_iso, now  # noqa: E402
from app.web import pagehelp  # noqa: E402

log = logging.getLogger("incident-monitor.web")
HERE = Path(__file__).resolve().parent
LIVE_911_TYPES = {"boone_cad", "metro911_live", "html_table", "json_mapping"}
SESSION_COOKIE = "__Host-im_session"
PRE_COOKIE = "__Host-im_pre"

MESSAGES = {
    "saved": "Saved.",
    "reset": "Reset to default.",
    "added": "Network added.",
    "removed": "Removed.",
    "enabled": "Enabled.",
    "disabled": "Paused.",
    "password": "Password changed. Other sessions were signed out.",
    "mfa": "Authenticator app set up.",
    "collect": "Collection requested. The collector picks it up within 15 seconds.",
    "source_added": "Source added, paused. Test it, then resume it.",
    "source_saved": "Saved.",
    "source_paused": "Paused. Changing the address, type or mapping needs a new test before resuming.",
    "source_resumed": "Resumed. The collector picks it up within 15 seconds.",
    "source_retired": "Retired. Its run history is kept for the retention period.",
    "test_sent": "Test requested. This page refreshes until the result arrives (usually under a minute).",
    "signedout": "You've been signed out.",
}


async def _housekeeping() -> None:
    while True:
        try:
            await asyncio.to_thread(audit.purge, settings.get("audit_retention_days"))
            await asyncio.to_thread(auth.purge_sessions)
        except Exception:  # keep running; errors are logged without details from data
            log.exception("housekeeping failed")
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_web_databases()
    sources_mod.seed_built_ins()
    audit._key()  # refuse to start without the audit signing key
    for d in (config.FLAG_DIR, config.SHARED_DIR, config.INCIDENTS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    settings.publish_snapshot()
    task = asyncio.create_task(_housekeeping())
    yield
    task.cancel()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

_csp_cache = {"at": 0.0, "value": ""}


def content_security_policy() -> str:
    """Strict by default. If an admin set a map tile server, its https origin (and only it) may serve images."""
    if time.monotonic() - _csp_cache["at"] > 30:
        img = "'self' data:"
        try:
            img += tile_source(settings.get("map_tile_url"))
        except Exception:
            pass
        _csp_cache["value"] = (f"default-src 'self'; img-src {img}; style-src 'self'; script-src 'self'; "
                               "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
                               "frame-ancestors 'self'")
        _csp_cache["at"] = time.monotonic()
    return _csp_cache["value"]


def tile_source(tiles: str) -> str:
    """The CSP source for the tile server: its exact https host and port, or *.rest when the address starts
    with {s}. (the usual a/b/c sub-domains). The setting's validation already refuses anything odd."""
    if not tiles:
        return ""
    netloc = urlsplit(tiles).netloc.lower()
    wildcard = netloc.startswith("{s}.")
    if wildcard:
        netloc = netloc[4:]
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+(:\d{1,5})?", netloc):
        return ""
    return f" https://{'*.' if wildcard else ''}{netloc}"


def reset_csp_cache() -> None:
    _csp_cache["at"] = 0.0


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    if "content-security-policy" not in resp.headers:  # branding files set their own, stricter policy
        resp.headers["Content-Security-Policy"] = content_security_policy()
    return resp
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")  # autoescape is on for .html
templates.env.globals["version"] = config.VERSION
ET_ZONE = ZoneInfo("America/New_York")


def _et(value) -> str:
    """ISO UTC text -> 'Dec 4, 9:09 PM' in Eastern time, for display."""
    dt = parse_iso(str(value or ""))
    return dt.astimezone(ET_ZONE).strftime("%b %-d, %-I:%M %p") if dt else ""


templates.env.filters["et"] = _et


# ---------- request helpers ----------
def ip_of(request: Request) -> str:
    return netaccess.client_ip(request.client.host if request.client else None, request.headers)


def session_of(request: Request, touch: bool = True):
    return auth.load_session(request.cookies.get(SESSION_COOKIE), touch=touch)


def who(request: Request, touch: bool = True) -> tuple[auth.Principal | None, object]:
    """(principal, session row). A guest principal if the browser is on a permitted network."""
    row = session_of(request, touch)
    principal = auth.principal_for_session(row)
    if principal is None:
        network = netaccess.guest_network_for(ip_of(request))
        if network:
            principal = auth.Principal(None, "guest", set(), "guest", guest_network=network)
    return principal, row


def same_origin(request: Request) -> bool:
    """Reject cross-site form posts.

    Modern browsers send Sec-Fetch-Site, which web pages can't set or forge; it must be "same-origin".
    Because the proxy sends Referrer-Policy: no-referrer, browsers may send "Origin: null" on our own forms,
    so Origin is only used when Sec-Fetch-Site is absent, and then it must match the Host we were reached at.
    The per-session CSRF token is checked as well.
    """
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None:
        return fetch_site == "same-origin"
    origin = request.headers.get("origin")
    if not origin or origin == "null":
        return False
    parts = urlsplit(origin)
    return parts.scheme == "https" and parts.netloc == request.headers.get("host", "")


def base_context(request: Request, principal, row, **extra) -> dict:
    s = settings.all_values()
    msg = MESSAGES.get(request.query_params.get("msg", ""))
    return {"request": request, "s": s, "p": principal, "csrf": row["csrf"] if row else "",
            "msg": msg, "logo_ok": bool(security.safe_brand_file(s["brand_logo"])),
            "icon_file": bool(security.safe_brand_file(s["brand_icon"])), "version": config.VERSION, **extra}


def render(request: Request, name: str, ctx: dict, status: int = 200) -> HTMLResponse:
    resp = templates.TemplateResponse(request, name, ctx, status_code=status)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def to_signin(request: Request) -> RedirectResponse:
    return RedirectResponse("/signin", status_code=303)


def set_session_cookie(resp: Response, token: str) -> None:
    resp.set_cookie(SESSION_COOKIE, token, secure=True, httponly=True, samesite="strict", path="/")


async def read_form(request: Request) -> dict:
    """Parse the posted form on the event loop; handlers themselves are plain functions, which FastAPI runs
    in a thread pool so bcrypt and SQLite never block other requests."""
    form = await request.form()
    return {k: v for k, v in form.items() if isinstance(v, str)}


def checked_form(request: Request, row, form: dict) -> dict | None:
    """The form if the post is same-origin and carries this session's CSRF token, else None."""
    if row is None or not same_origin(request):
        return None
    if not security.hmac_equal(form.get("csrf", ""), row["csrf"]):
        return None
    return form


def forbidden(request: Request) -> HTMLResponse:
    return render(request, "error.html", {"request": request, "s": settings.all_values(), "p": None,
                                          "title": "Not allowed",
                                          "text": "Your account doesn't have access to this page."}, 403)


# ---------- errors ----------
@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    text = "That page doesn't exist." if exc.status_code == 404 else "The request couldn't be completed."
    return render(request, "error.html", {"request": request, "s": settings.all_values(), "p": None,
                                          "title": f"Error {exc.status_code}", "text": text}, exc.status_code)


@app.exception_handler(RequestValidationError)
async def bad_request(request: Request, exc: RequestValidationError):
    return render(request, "error.html", {"request": request, "s": settings.all_values(), "p": None,
                                          "title": "Error 404", "text": "That page doesn't exist."}, 404)


@app.exception_handler(Exception)
async def server_error(request: Request, exc: Exception):
    log.exception("unhandled error on %s", request.url.path)
    detail = None
    try:
        principal, _ = who(request)
        if principal and principal.is_admin and settings.get("show_tracebacks"):
            detail = f"{type(exc).__name__}: {exc}"
    except Exception:
        pass
    return render(request, "error.html", {"request": request, "s": settings.all_values(), "p": None,
                                          "title": "Something went wrong",
                                          "text": "The error has been logged. Try again, or run status.sh on the server.",
                                          "detail": detail}, 500)


# ---------- public endpoints ----------
@app.get("/healthz")
def healthz() -> PlainTextResponse:
    return PlainTextResponse("ok")


@app.get("/theme.css")
def theme_css() -> Response:
    color = settings.get("brand_color")  # validated #rrggbb
    return Response(f":root{{--brand:{color};}}\n", media_type="text/css",
                    headers={"Cache-Control": "no-cache"})


@app.get("/branding/{name}")
def branding(name: str):
    path = security.safe_brand_file(name)
    if path is None:
        raise StarletteHTTPException(404)
    resp = FileResponse(path)
    resp.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


# ---------- sign-in ----------
@app.get("/signin")
def signin_page(request: Request):
    pre = security.new_token()
    resp = render(request, "signin.html", {"request": request, "s": settings.all_values(), "p": None,
                                            "csrf": pre, "msg": MESSAGES.get(request.query_params.get("msg", ""))})
    resp.set_cookie(PRE_COOKIE, pre, secure=True, httponly=True, samesite="strict", path="/", max_age=900)
    return resp


@app.post("/signin")
def signin(request: Request, username: str = Form(""), password: str = Form(""), csrf: str = Form("")):
    ip = ip_of(request)
    if not same_origin(request) or not security.hmac_equal(csrf, request.cookies.get(PRE_COOKIE, "")):
        return RedirectResponse("/signin", status_code=303)
    result, account_id = auth.check_password_step(username, password, ip)
    if result != "ok":
        # Only record names of real accounts: a password typed into the name box must not be kept.
        known = auth.find_account(username)
        label = known["username"] if known else "unknown:" + security.token_hash(username.strip().lower())[:8]
        audit.record("signin.failed", audit.Actor(known["id"] if known else None, label, auth.METHOD, ip),
                     reason=result)
        status = 429 if result == "throttled" else 401
        return render(request, "signin.html", {"request": request, "s": settings.all_values(), "p": None,
                                                "csrf": csrf, "error": "Sign-in failed. Check your user name and "
                                                "password. Repeated failures lock the account for a while."}, status)
    stage = "mfa" if auth.has_mfa(account_id) else ("enrol" if "admin" in auth.roles_of(account_id) else "full")
    token, _ = auth.create_session(account_id, stage)
    if stage == "full":
        audit.record("signin.ok", audit.Actor(account_id, username.strip(), auth.METHOD, ip), mfa=False)
        resp = RedirectResponse("/", status_code=303)
    else:
        resp = RedirectResponse("/signin/mfa" if stage == "mfa" else "/signin/enrol", status_code=303)
    set_session_cookie(resp, token)
    resp.delete_cookie(PRE_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return resp


def _pending(request: Request, stage: str):
    row = session_of(request)
    return row if row is not None and row["stage"] == stage else None


@app.get("/signin/mfa")
def mfa_page(request: Request):
    row = _pending(request, "mfa")
    if row is None:
        return to_signin(request)
    return render(request, "mfa.html", {"request": request, "s": settings.all_values(), "p": None, "csrf": row["csrf"]})


@app.post("/signin/mfa")
def mfa_submit(request: Request, form: dict = Depends(read_form)):
    row = _pending(request, "mfa")
    form = checked_form(request, row, form)
    if form is None:
        return to_signin(request)
    ip = ip_of(request)
    account = auth.get_account(row["account_id"])
    if not auth.check_mfa_code(row["account_id"], form.get("code", ""), ip):
        return render(request, "mfa.html", {"request": request, "s": settings.all_values(), "p": None,
                                             "csrf": row["csrf"], "error": "That code didn't work. Codes change every "
                                             "30 seconds; each can be used once."}, 401)
    auth.end_session(request.cookies.get(SESSION_COOKIE))
    token, _ = auth.create_session(row["account_id"], "full", mfa=True)  # new token each step: no fixation
    audit.record("signin.ok", audit.Actor(account["id"], account["username"], auth.METHOD, ip), mfa=True)
    resp = RedirectResponse("/", status_code=303)
    set_session_cookie(resp, token)
    return resp


def _qr_data_uri(uri: str) -> str:
    return segno.make(uri, error="m").svg_data_uri(scale=5, dark="#000", light="#fff")


def _enrol_context(request: Request, row, account, error: str | None = None) -> dict:
    secret = row["pending_secret"]
    if not secret:
        secret = security.new_totp_secret()
        auth.set_pending_secret(request.cookies.get(SESSION_COOKIE), secret)
    s = settings.all_values()
    uri = security.totp_uri(secret, account["username"], s["brand_name"])
    return {"request": request, "s": s, "p": None, "csrf": row["csrf"], "qr": _qr_data_uri(uri),
            "secret": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)), "error": error}


@app.get("/signin/enrol")
def enrol_page(request: Request):
    row = _pending(request, "enrol")
    if row is None:
        return to_signin(request)
    return render(request, "enrol.html", _enrol_context(request, row, auth.get_account(row["account_id"])))


@app.post("/signin/enrol")
def enrol_submit(request: Request, form: dict = Depends(read_form)):
    row = _pending(request, "enrol")
    form = checked_form(request, row, form)
    if form is None or not row["pending_secret"]:
        return to_signin(request)
    return _finish_enrol(request, row, form.get("code", ""), next_stage_full=True)


def _finish_enrol(request: Request, row, code: str, next_stage_full: bool):
    account = auth.get_account(row["account_id"])
    ip = ip_of(request)
    step = security.check_totp(row["pending_secret"], code, 0)
    if step is None:
        ctx = _enrol_context(request, row, account, "That code didn't match. Check the time on your phone and try again.")
        return render(request, "enrol.html", ctx, 400)
    codes, hashes = security.new_recovery_codes()
    actor = audit.Actor(account["id"], account["username"], auth.METHOD, ip)
    auth.save_mfa(account["id"], row["pending_secret"], hashes, actor)
    with db.connect("accounts") as conn:
        conn.execute("UPDATE mfa SET last_step = ? WHERE account_id = ?", (step, account["id"]))
    auth.end_session(request.cookies.get(SESSION_COOKIE))
    token, csrf = auth.create_session(account["id"], "full", mfa=True)
    if next_stage_full:
        audit.record("signin.ok", actor, mfa=True)
    resp = render(request, "recovery.html", {"request": request, "s": settings.all_values(), "p": None,
                                              "codes": codes, "csrf": csrf})
    set_session_cookie(resp, token)
    return resp


@app.post("/signout")
def signout(request: Request, form: dict = Depends(read_form)):
    row = session_of(request)
    form = checked_form(request, row, form)
    if form is not None:
        account = auth.get_account(row["account_id"])
        audit.record("signout", audit.Actor(row["account_id"], account["username"] if account else "-",
                                            auth.METHOD, ip_of(request)))
        auth.end_session(request.cookies.get(SESSION_COOKIE))
    resp = RedirectResponse("/signin?msg=signedout", status_code=303)
    resp.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return resp


# ---------- viewer pages ----------
def _collector_status() -> dict:
    try:
        with db.connect("incidents", readonly=True) as conn:
            rows = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta")}
    except Exception:
        return {"heartbeat": None, "age_min": None}
    hb = parse_iso(rows.get("heartbeat"))
    return {"heartbeat": rows.get("heartbeat"), "age_min": int((now() - hb).total_seconds() // 60) if hb else None}


def _viewer(request: Request):
    principal, row = who(request)
    if principal is None:
        return None, None, to_signin(request)
    if not principal.can_view():
        return None, None, forbidden(request)
    return principal, row, None


def _feed_filters(request: Request) -> dict:
    q = request.query_params
    window = q.get("h", "24") if q.get("h", "24") in incidents.WINDOWS else "24"
    county = places.county_name(q.get("county", "")) or ""
    type_ = q.get("type", "") if q.get("type", "") in TYPES else ""
    prio = q.get("p", "1") if q.get("p", "1") in ("1", "2", "3") else "1"
    return {"h": window, "county": county, "type": type_, "p": prio}


@app.get("/")
def map_page(request: Request):
    principal, row, deny = _viewer(request)
    if deny:
        return deny
    s = settings.all_values()
    return render(request, "map.html", base_context(
        request, principal, row, about=pagehelp.about("map", s), full_width=True,
        counties=sorted(places.counties()), types=TYPE_LABEL,
        sources=[{"id": x["id"], "name": x["name"]} for x in sources_mod.list_sources()]))


@app.get("/api/incidents")
def api_incidents(request: Request):
    """What the map polls. Guests on permitted networks may read it; it never includes anything an admin page
    shows, and item links only for signed-in users."""
    principal, _ = who(request, touch=False)  # polling isn't activity: idle sessions still time out
    if principal is None or not principal.can_view():
        return Response('{"error": "sign-in required"}', status_code=401, media_type="application/json",
                        headers={"Cache-Control": "no-store"})
    s = settings.all_values()
    meta = incidents.meta()
    items, readable = incidents.map_data(include_links=not principal.is_guest)
    used = {r["source_id"] for i in items for r in i["reports"]}
    body = {
        "generated_at": now().isoformat(timespec="seconds"),
        "newest_success": incidents.newest_success(),
        "collector_heartbeat": meta.get("heartbeat"),
        "blocked": meta.get("blocked") or "",
        "settings": {k: s[k] for k in ("refresh_seconds", "live_max_age_min", "alert_min_priority",
                                       "wall_cycle_seconds", "incident_retention_days")},
        "sources": {x["id"]: {"name": x["name"], "url": x["url"]}
                    for x in sources_mod.list_sources(include_retired=True) if x["id"] in used},
        "data_error": not readable,
        "incidents": items,
    }
    return Response(json.dumps(body, separators=(",", ":")), media_type="application/json",
                    headers={"Cache-Control": "no-store"})


@app.get("/list")
def home(request: Request):
    principal, row, deny = _viewer(request)
    if deny:
        return deny
    s = settings.all_values()
    f = _feed_filters(request)
    items = incidents.feed(incidents.WINDOWS[f["h"]], f["county"], f["type"], int(f["p"]))
    newest = parse_iso(incidents.newest_success())
    age = int((now() - newest).total_seconds() // 60) if newest else None
    return render(request, "home.html", base_context(
        request, principal, row, about=pagehelp.about("home", s), collector=_collector_status(), items=items, f=f,
        counties=sorted(places.counties()), types=TYPE_LABEL, age=age, blocked=incidents.meta().get("blocked"),
        names={x["id"]: x["name"] for x in sources_mod.list_sources(include_retired=True)}))


@app.get("/feed.csv")
def feed_csv(request: Request):
    principal, row = _signed_in(request)
    if principal is None or not principal.can_view():
        return to_signin(request)
    f = _feed_filters(request)
    items = incidents.feed(incidents.WINDOWS[f["h"]], f["county"], f["type"], int(f["p"]))
    audit.record("export.feed_csv", principal.actor(ip_of(request)), rows=len(items), filters=f)
    body = security.to_csv(
        ["reported_utc", "status", "type", "priority", "town", "county", "location", "precision", "summary", "sources"],
        [[i["time_reported"], i["status"], i["type_label"], i["priority"], i["town"], i["county"], i["location_text"],
          i["precision"], i["summary"], " ".join(i["sources"])] for i in items])
    return Response(body, media_type="text/csv", headers={
        "Content-Disposition": 'attachment; filename="incidents.csv"', "Cache-Control": "no-store"})


@app.get("/incident/{incident_id}")
def incident_page(request: Request, incident_id: str):
    principal, row, deny = _viewer(request)
    if deny:
        return deny
    inc, reports = incidents.incident(int(incident_id)) if incident_id.isdigit() and len(incident_id) < 12 else (None, [])
    if inc is None:
        raise StarletteHTTPException(404)
    names = {x["id"]: x for x in sources_mod.list_sources(include_retired=True)}
    return render(request, "incident.html", base_context(request, principal, row, inc=inc, reports=reports,
                                                         names=names, about=pagehelp.about("incident", settings.all_values())))


@app.get("/coverage")
def coverage(request: Request):
    principal, row, deny = _viewer(request)
    if deny:
        return deny
    s = settings.all_values()
    srcs = sources_mod.list_sources()
    health = sources_mod.health()
    live_counties = sorted({x["county"] for x in srcs if x["state"] == "active" and x["source_type"] in LIVE_911_TYPES
                            and x["county"]})
    no_live = [c for c in sorted(places.counties()) if c not in live_counties]
    return render(request, "coverage.html", base_context(
        request, principal, row, about=pagehelp.about("coverage", s), collector=_collector_status(), sources=srcs,
        health=health, live_counties=live_counties, no_live=no_live, blocked=incidents.meta().get("blocked")))


@app.post("/collect-now")
def collect_now(request: Request, form: dict = Depends(read_form)):
    principal, row = who(request)
    if principal is None or not principal.is_admin or not principal.session_mfa:
        return forbidden(request)
    form = checked_form(request, row, form)
    if form is None:
        return RedirectResponse("/coverage", status_code=303)
    config.FLAG_DIR.mkdir(parents=True, exist_ok=True)
    (config.FLAG_DIR / "collect-now").write_text("1")
    audit.record("collect.now", principal.actor(ip_of(request)))
    return RedirectResponse("/coverage?msg=collect", status_code=303)


# ---------- own account ----------
def _signed_in(request: Request):
    row = session_of(request)
    principal = auth.principal_for_session(row)
    return principal, row


@app.get("/account")
def account_page(request: Request):
    principal, row = _signed_in(request)
    if principal is None:
        return to_signin(request)
    return render(request, "account.html", base_context(request, principal, row))


@app.post("/account/password")
def account_password(request: Request, form: dict = Depends(read_form)):
    principal, row = _signed_in(request)
    form = checked_form(request, row, form)
    if principal is None or form is None:
        return to_signin(request)
    account = auth.get_account(principal.account_id)
    error = None
    if not security.check_password(form.get("current", ""), account["password_hash"]):
        error = "Your current password isn't right."
    elif form.get("new", "") != form.get("confirm", ""):
        error = "The two new passwords don't match."
    else:
        error = security.password_problem(form.get("new", ""))
    if error:
        return render(request, "account.html", base_context(request, principal, row, error=error), 400)
    auth.set_password(principal.account_id, form.get("new", ""), principal.actor(ip_of(request)))
    token, _ = auth.create_session(principal.account_id, "full", mfa=principal.session_mfa)
    resp = RedirectResponse("/account?msg=password", status_code=303)
    set_session_cookie(resp, token)
    return resp


@app.post("/account/mfa")
def account_mfa_start(request: Request, form: dict = Depends(read_form)):
    """Signed-in user (re)enrolls an authenticator: drops to the enrol stage on a fresh session.
    Proof is required first: a current code if MFA is already on, otherwise the account password,
    so a stolen session alone can't bind someone else's authenticator."""
    principal, row = _signed_in(request)
    form = checked_form(request, row, form)
    if principal is None or form is None:
        return to_signin(request)
    ip = ip_of(request)
    if principal.has_mfa:
        if not auth.check_mfa_code(principal.account_id, form.get("code", ""), ip, False):
            return render(request, "account.html", base_context(request, principal, row,
                          error="Enter a current code from your authenticator app to replace it."), 400)
    else:
        account = auth.get_account(principal.account_id)
        if not security.check_password(form.get("current", ""), account["password_hash"]):
            auth._register_failure(principal.account_id)
            return render(request, "account.html", base_context(request, principal, row,
                          error="Enter your current password to turn on MFA."), 400)
    auth.end_session(request.cookies.get(SESSION_COOKIE))
    token, _ = auth.create_session(principal.account_id, "enrol")
    resp = RedirectResponse("/signin/enrol", status_code=303)
    set_session_cookie(resp, token)
    return resp


# ---------- admin ----------
def _admin(request: Request):
    principal, row = _signed_in(request)
    if principal is None:
        return None, None, to_signin(request)
    # Admin pages need this session to have passed MFA, not just an account that has MFA.
    if not principal.is_admin or not principal.has_mfa or not principal.session_mfa:
        return None, None, forbidden(request)
    return principal, row, None


def _setup_checklist() -> list[dict]:
    s = settings.all_values()
    items = []
    items.append({"ok": bool(s["fetch_contact"]), "text": "Contact email for sources is set",
                  "fix": "Settings > Collection > Contact email for sources. Collection waits until it's set."})
    bad = settings.invalid_stored()
    items.append({"ok": not bad, "text": "All stored settings are valid",
                  "fix": "Fix or reset: " + ", ".join(bad) if bad else ""})
    public = [n["name"] for n in netaccess.list_networks() if n["public_confirmed"] and n["enabled"]]
    items.append({"ok": not public, "text": "No public networks can view without sign-in",
                  "fix": "Review on the Access page: " + ", ".join(public) if public else ""})
    hb = _collector_status()
    items.append({"ok": hb["age_min"] is not None and hb["age_min"] <= 5, "text": "Collector is running",
                  "fix": "Run status.sh on the server and check the collector's log lines."})
    purge_err = incidents.meta().get("raw_purge_error")
    items.append({"ok": not purge_err, "text": "Old original pages are being tidied away",
                  "fix": "The collector can't delete expired pages in data/raw (since " + (purge_err or "") +
                  "). Run setup.sh on the server to fix folder permissions." if purge_err else ""})
    admins_without_mfa = [a["username"] for a in auth.list_accounts() if "admin" in a["roles"] and not a["mfa"]]
    items.append({"ok": not admins_without_mfa, "text": "Every admin has MFA set up",
                  "fix": "They'll be asked to set it up at next sign-in: " + ", ".join(admins_without_mfa)
                  if admins_without_mfa else ""})
    return items


@app.get("/admin")
def admin_index(request: Request):
    principal, row, deny = _admin(request)
    if deny:
        return deny
    return render(request, "admin_index.html", base_context(request, principal, row, checklist=_setup_checklist()))


def _step_up_ok(principal, form, ip) -> bool:
    return auth.check_mfa_code(principal.account_id, form.get("mfa_code", ""), ip, allow_recovery=False)


@app.get("/admin/settings")
def admin_settings(request: Request):
    principal, row, deny = _admin(request)
    if deny:
        return deny
    s = settings.all_values()
    names = {a["id"]: a["username"] for a in auth.list_accounts()}
    return render(request, "admin_settings.html", base_context(
        request, principal, row, groups=GROUPS, items=settings.details(), names=names,
        about=pagehelp.about("settings", s), error=None, error_key=None))


@app.post("/admin/settings/{key}")
def admin_setting_change(request: Request, key: str, form: dict = Depends(read_form)):
    principal, row, deny = _admin(request)
    if deny:
        return deny
    form = checked_form(request, row, form)
    if form is None or key not in BY_KEY:
        return RedirectResponse("/admin/settings", status_code=303)
    s = BY_KEY[key]
    ip = ip_of(request)
    action = form.get("action", "save")
    error = None
    if s.sensitive and not _step_up_ok(principal, form, ip):
        error = "Enter a current code from your authenticator app to change this setting."
    else:
        try:
            if action == "reset":
                settings.reset(key, principal.actor(ip))
            else:
                raw = form.get("value", "")
                if s.kind == "bool":
                    raw = "on" if form.get("value") else "off"
                if key == "trusted_proxies":
                    netaccess.check_trusted_against_guests(s.validate(raw))
                settings.change(key, raw, principal.actor(ip))
            if key in ("map_tile_url", "map_tile_attribution"):
                reset_csp_cache()
        except ValueError as exc:
            error = str(exc)
    if error:
        names = {a["id"]: a["username"] for a in auth.list_accounts()}
        return render(request, "admin_settings.html", base_context(
            request, principal, row, groups=GROUPS, items=settings.details(), names=names,
            about=pagehelp.about("settings", settings.all_values()), error=error, error_key=key), 400)
    return RedirectResponse(f"/admin/settings?msg={'reset' if action == 'reset' else 'saved'}#{key}", status_code=303)


@app.get("/admin/access")
def admin_access(request: Request):
    principal, row, deny = _admin(request)
    if deny:
        return deny
    ip = ip_of(request)
    return render(request, "admin_access.html", base_context(
        request, principal, row, networks=netaccess.list_networks(), my_ip=ip,
        about=pagehelp.about("access", settings.all_values(), {"ip": ip}), error=None, form={}))


@app.post("/admin/access/add")
def admin_access_add(request: Request, form: dict = Depends(read_form)):
    principal, row, deny = _admin(request)
    if deny:
        return deny
    form = checked_form(request, row, form)
    if form is None:
        return RedirectResponse("/admin/access", status_code=303)
    ip = ip_of(request)
    error = None
    warnings = []
    if not _step_up_ok(principal, form, ip):
        error = "Enter a current code from your authenticator app to change the access list."
    else:
        try:
            checked = netaccess.add(form.get("name", ""), form.get("cidr", ""), form.get("note", ""),
                                    bool(form.get("confirm_public")), principal.actor(ip))
            warnings = checked.warnings
        except ValueError as exc:
            error = str(exc)
    if error:
        return render(request, "admin_access.html", base_context(
            request, principal, row, networks=netaccess.list_networks(), my_ip=ip,
            about=pagehelp.about("access", settings.all_values(), {"ip": ip}), error=error,
            form={k: form.get(k, "") for k in ("name", "cidr", "note")}), 400)
    if warnings:
        return render(request, "admin_access.html", base_context(
            request, principal, row, networks=netaccess.list_networks(), my_ip=ip,
            about=pagehelp.about("access", settings.all_values(), {"ip": ip}), error=None, form={},
            warnings=warnings))
    return RedirectResponse("/admin/access?msg=added", status_code=303)


@app.post("/admin/access/{network_id}/{action}")
def admin_access_action(request: Request, network_id: str, action: str, form: dict = Depends(read_form)):
    principal, row, deny = _admin(request)
    if deny:
        return deny
    form = checked_form(request, row, form)
    if form is None or action not in ("enable", "disable", "remove") or not network_id.isdigit():
        return RedirectResponse("/admin/access", status_code=303)
    network_id = int(network_id)
    ip = ip_of(request)
    if not _step_up_ok(principal, form, ip):
        return render(request, "admin_access.html", base_context(
            request, principal, row, networks=netaccess.list_networks(), my_ip=ip,
            about=pagehelp.about("access", settings.all_values(), {"ip": ip}),
            error="Enter a current code from your authenticator app to change the access list.", form={}), 400)
    if action == "remove":
        netaccess.remove(network_id, principal.actor(ip))
        msg = "removed"
    else:
        netaccess.set_enabled(network_id, action == "enable", principal.actor(ip))
        msg = "enabled" if action == "enable" else "disabled"
    return RedirectResponse(f"/admin/access?msg={msg}", status_code=303)


@app.get("/admin/users")
def admin_users(request: Request):
    principal, row, deny = _admin(request)
    if deny:
        return deny
    return render(request, "admin_users.html", base_context(
        request, principal, row, accounts=auth.list_accounts(), about=pagehelp.about("users", settings.all_values()),
        now_iso=now().isoformat()))


@app.get("/admin/audit")
def admin_audit(request: Request):
    principal, row, deny = _admin(request)
    if deny:
        return deny
    ok, message, _ = audit.verify()
    return render(request, "admin_audit.html", base_context(
        request, principal, row, entries=audit.latest(200), verify_ok=ok, verify_msg=message,
        about=pagehelp.about("audit", settings.all_values())))


@app.get("/admin/audit.csv")
def admin_audit_csv(request: Request):
    principal, row, deny = _admin(request)
    if deny:
        return deny
    entries = audit.latest(100000)
    audit.record("export.audit_csv", principal.actor(ip_of(request)), rows=len(entries))
    body = security.to_csv(["seq", "at", "actor", "method", "ip", "action", "details", "hash"],
                           [[e["seq"], e["at"], e["actor"], e["method"], e["ip"], e["action"], e["details"], e["hash"]]
                            for e in entries])
    return Response(body, media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="audit-log.csv"', "Cache-Control": "no-store"})


# ---------- admin: sources ----------
SOURCE_ID = re.compile(r"^[a-z0-9]{1,24}$")


def _source_page_ctx(request, principal, row, **extra):
    from app.collector.parsers import GENERIC, TYPES as SOURCE_TYPES
    return base_context(request, principal, row, types=SOURCE_TYPES, generic=GENERIC,
                        counties=sorted(places.counties()), about=pagehelp.about("sources", settings.all_values()),
                        **extra)


@app.get("/admin/sources")
def admin_sources(request: Request):
    principal, row, deny = _admin(request)
    if deny:
        return deny
    show_retired = request.query_params.get("retired") == "1"
    return render(request, "admin_sources.html", _source_page_ctx(
        request, principal, row, sources=sources_mod.list_sources(include_retired=show_retired),
        health=sources_mod.health(), show_retired=show_retired, error=None, form={}))


@app.post("/admin/sources/add")
def admin_source_add(request: Request, form: dict = Depends(read_form)):
    principal, row, deny = _admin(request)
    if deny:
        return deny
    form = checked_form(request, row, form)
    if form is None:
        return RedirectResponse("/admin/sources", status_code=303)
    ip = ip_of(request)
    error = None
    if not _step_up_ok(principal, form, ip):
        error = "Enter a current code from your authenticator app to add a source."
    else:
        try:
            sid = sources_mod.add(form, principal.actor(ip))
            return RedirectResponse(f"/admin/sources/{sid}?msg=source_added", status_code=303)
        except ValueError as exc:
            error = str(exc)
    return render(request, "admin_sources.html", _source_page_ctx(
        request, principal, row, sources=sources_mod.list_sources(), health=sources_mod.health(), show_retired=False,
        error=error, form={k: v for k, v in form.items() if k not in ("csrf", "mfa_code")}), 400)


def _source_detail(request, principal, row, source, error=None, status=200):
    req = request.query_params.get("test", "")
    test_meta, test_row = sources_mod.test_result(req) if req else (None, None)
    if test_meta and test_meta["source_id"] != source["id"]:
        test_meta, test_row = None, None
    test_preview = []
    if test_row is not None:
        try:
            test_preview = json.loads(test_row["preview"] or "[]")[:20]
        except ValueError:
            test_preview = []
        if test_row["finished_at"] and test_row["ok"]:
            sources_mod.record_test_pass(test_meta, test_row)
            source = sources_mod.get(source["id"])
    return render(request, "admin_source.html", _source_page_ctx(
        request, principal, row, src=source, runs=incidents.recent_runs(source["id"]), test_req=req if test_meta else "",
        test_row=test_row, test_preview=test_preview, resume_problem=sources_mod.resume_problem(source), error=error),
        status)


@app.get("/admin/sources/{source_id}")
def admin_source(request: Request, source_id: str):
    principal, row, deny = _admin(request)
    if deny:
        return deny
    source = sources_mod.get(source_id) if SOURCE_ID.match(source_id) else None
    if source is None:
        raise StarletteHTTPException(404)
    return _source_detail(request, principal, row, source)


@app.post("/admin/sources/{source_id}/{action}")
def admin_source_action(request: Request, source_id: str, action: str, form: dict = Depends(read_form)):
    principal, row, deny = _admin(request)
    if deny:
        return deny
    form = checked_form(request, row, form)
    source = sources_mod.get(source_id) if SOURCE_ID.match(source_id) else None
    if form is None or source is None or action not in ("edit", "test", "pause", "resume", "retire"):
        return RedirectResponse("/admin/sources", status_code=303)
    ip = ip_of(request)
    actor = principal.actor(ip)
    try:
        if action == "edit":
            if not _step_up_ok(principal, form, ip):
                raise ValueError("Enter a current code from your authenticator app to change a source.")
            paused = sources_mod.edit(source_id, form, actor)
            return RedirectResponse(f"/admin/sources/{source_id}?msg={'source_paused' if paused else 'source_saved'}",
                                    status_code=303)
        if action == "test":
            req = sources_mod.request_test(source_id, actor)
            return RedirectResponse(f"/admin/sources/{source_id}?test={req}&msg=test_sent", status_code=303)
        state = {"pause": "paused", "resume": "active", "retire": "retired"}[action]
        sources_mod.set_state(source_id, state, form.get("reason", ""), actor)
        if state == "retired":
            return RedirectResponse("/admin/sources?msg=source_retired", status_code=303)
        return RedirectResponse(f"/admin/sources/{source_id}?msg=source_{'paused' if state == 'paused' else 'resumed'}",
                                status_code=303)
    except ValueError as exc:
        return _source_detail(request, principal, row, sources_mod.get(source_id), error=str(exc), status=400)
