"""Server-side admin commands. Run through the scripts (add-user.sh, show-settings.sh and others),
which call: docker compose run --rm web python -m app.cli ..."""
from __future__ import annotations

import argparse
import getpass
import sys

from app import audit, auth, db, netaccess, settings
from app.settings_schema import BY_KEY, SETTINGS

CLI = audit.Actor(None, "cli", "cli", "server")


def _ask_password() -> str:
    while True:
        first = getpass.getpass("New password (12 or more characters): ")
        problem = auth.security.password_problem(first)
        if problem:
            print(problem)
            continue
        if getpass.getpass("Type it again: ") != first:
            print("Those didn't match. Try again.")
            continue
        return first


def _account(name: str):
    acct = auth.find_account(name)
    if acct is None:
        sys.exit(f"No user called '{name}'. Run: bash add-user.sh list")
    return acct


def cmd_user(a) -> None:
    if a.action == "list":
        rows = auth.list_accounts()
        if not rows:
            print("No users yet. Add the first admin: bash add-user.sh add YOURNAME --role admin")
        for r in rows:
            state = "disabled" if r["disabled"] else ("locked" if r["locked_until"] else "active")
            print(f"{r['username']:<24} roles={','.join(r['roles']) or 'none'}  mfa={'on' if r['mfa'] else 'off'}  {state}")
        return
    if not a.name:
        sys.exit("Give a user name.")
    if a.action == "add":
        roles = a.role or ["viewer"]
        try:
            auth.create_account(a.name, _ask_password(), roles, a.email or "", CLI)
        except ValueError as exc:
            sys.exit(str(exc))
        extra = " They'll set up MFA at first sign-in." if "admin" in roles else ""
        print(f"Added {a.name} with roles: {', '.join(roles)}.{extra}")
        return
    acct = _account(a.name)
    if a.action == "reset-password":
        auth.set_password(acct["id"], _ask_password(), CLI)
        print("Password changed and the user's sessions were signed out.")
    elif a.action == "reset-mfa":
        auth.reset_mfa(acct["id"], CLI)
        print("MFA removed. Admins must set it up again at next sign-in.")
    elif a.action == "unlock":
        auth.unlock(acct["id"], CLI)
        print("Unlocked.")
    elif a.action == "disable":
        auth.set_disabled(acct["id"], True, CLI)
        print("Disabled and signed out.")
    elif a.action == "enable":
        auth.set_disabled(acct["id"], False, CLI)
        print("Enabled.")
    elif a.action == "roles":
        try:
            auth.set_roles(acct["id"], a.role or [], CLI)
        except ValueError as exc:
            sys.exit(str(exc))
        print(f"Roles now: {', '.join(a.role or []) or 'none (no access)'}")
    elif a.action == "remove":
        if input(f"Type the user name '{a.name}' to confirm removal: ").strip() != a.name:
            sys.exit("Not removed.")
        auth.remove_account(acct["id"], CLI)
        print("Removed. Their audit log entries are kept.")


def cmd_settings(a) -> None:
    if a.action == "show":
        values = settings.all_values()
        changed = {d["s"].key for d in settings.details() if d["changed"]}
        bad = set(settings.invalid_stored())
        group = None
        for s in SETTINGS:
            if s.group != group:
                group = s.group
                print(f"\n[{group}]")
            mark = "INVALID (using default)" if s.key in bad else ("changed" if s.key in changed else "default")
            print(f"  {s.key:<28} = {values[s.key]!r:<30} {mark}")
        return
    if a.action == "reset":
        if not a.key or a.key not in BY_KEY:
            sys.exit("Give a setting name from: bash show-settings.sh")
        print("Reset to default." if settings.reset(a.key, CLI) else "It was already at its default.")


def cmd_access(a) -> None:
    if a.action == "list":
        rows = netaccess.list_networks()
        if not rows:
            print("No permitted networks: everyone must sign in.")
        for r in rows:
            print(f"{r['name']:<30} {r['cidr']:<22} {'on' if r['enabled'] else 'paused'}{'  PUBLIC' if r['public_confirmed'] else ''}")
    elif a.action == "disable":
        match = [r for r in netaccess.list_networks() if r["name"] == a.name]
        if not match:
            sys.exit("No network with that name. Run: bash access-networks.sh list")
        netaccess.set_enabled(match[0]["id"], False, CLI)
        print("Paused.")
    elif a.action == "disable-all":
        print(f"Paused {netaccess.disable_all(CLI)} network(s). Everyone must now sign in.")


def cmd_incident(a) -> None:
    """Everything stored about one incident and its reports. Nothing secret is stored there."""
    if not (a.id or "").isdigit():
        sys.exit("Give the incident number shown in its page address, e.g. bash show-incident.sh 42")
    with db.connect("incidents", readonly=True) as conn:
        inc = conn.execute("SELECT * FROM incidents WHERE id = ?", (int(a.id),)).fetchone()
        if not inc:
            sys.exit("No incident with that number (it may have aged out).")
        print("Incident", a.id)
        for k in inc.keys():
            print(f"  {k:<15} {inc[k]}")
        for r in conn.execute("SELECT * FROM reports WHERE incident_id = ? ORDER BY rank, time_reported", (int(a.id),)):
            print(f"\nReport {r['id']}")
            for k in r.keys():
                print(f"  {k:<15} {r[k]}")


def cmd_source(a) -> None:
    """A source's settings, its last 10 runs, and the newest original page still kept (admin use only)."""
    from app import sources as sources_mod
    s = sources_mod.get(a.id or "")
    if not s:
        sys.exit("No source with that id. The ids are listed on Admin > Sources (e.g. boone911).")
    print(f"Source {s['id']}")
    for k, v in s.items():
        print(f"  {k:<17} {v}")
    with db.connect("incidents", readonly=True) as conn:
        print("\nLast 10 runs (UTC):")
        for r in conn.execute("SELECT * FROM source_runs WHERE source_id = ? ORDER BY id DESC LIMIT 10", (s["id"],)):
            print(f"  {r['started']}  {'ok    ' if r['ok'] else 'FAILED'}  found={r['rows_found']} new={r['rows_new']}"
                  f" held_back={r['rows_rejected']}  {r['error'] or ''}")
    print("\n(The newest original page, if kept, is printed next by the collector container.)")


def cmd_audit(a) -> None:
    ok, message, _ = audit.verify()
    print(message)
    if not ok:
        sys.exit(1)


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="incident-monitor")
    sub = p.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("user")
    u.add_argument("action", choices=["add", "list", "reset-password", "reset-mfa", "unlock", "disable", "enable",
                                      "roles", "remove"])
    u.add_argument("name", nargs="?")
    u.add_argument("--role", action="append", choices=list(auth.ROLES))
    u.add_argument("--email")
    s = sub.add_parser("settings")
    s.add_argument("action", choices=["show", "reset"])
    s.add_argument("key", nargs="?")
    n = sub.add_parser("access")
    n.add_argument("action", choices=["list", "disable", "disable-all"])
    n.add_argument("name", nargs="?")
    sub.add_parser("audit").add_argument("action", choices=["verify"])
    i = sub.add_parser("incident")
    i.add_argument("id")
    so = sub.add_parser("source")
    so.add_argument("id")
    so.add_argument("--full", action="store_true", help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    db.init_web_databases()
    {"user": cmd_user, "settings": cmd_settings, "access": cmd_access, "audit": cmd_audit,
     "incident": cmd_incident, "source": cmd_source}[a.cmd](a)


if __name__ == "__main__":
    main()
