# incident-monitor

A self-hosted map and feed of public-safety incidents (crashes, fires, weather alerts, missing-person alerts),
collected from public sources, with personal details removed before anything is stored. It ships configured
for West Virginia.

It runs on your own Linux server in Docker. Only the collector container talks to the internet; the web app
only shows what was stored.

> **Release status.** This first release sets up the server, sign-in with MFA, settings, guest access and the
> audit log. Collecting from sources arrives in the next release, and the map after that. Until then the
> Map page is empty on purpose.

Not an emergency service and not affiliated with any agency. In an emergency, call 911.

## Pages

| Page | Shows | Who |
| --- | --- | --- |
| Map & Feed | Incidents on a county map with a newest-first feed (next releases) | Signed-in users, and guests on permitted networks |
| Coverage & Sources | Whether the collector is running; each source's health (next release) | Same; "Collect fresh data now" is admin-only |
| Admin > Setup checklist | What still needs doing, and how | Admins |
| Admin > Settings | Every database setting, its default, who changed it | Admins |
| Admin > Access | Networks allowed to view without signing in | Admins |
| Admin > Users | Accounts, roles, MFA status, locks | Admins (changes are made on the server) |
| Admin > Audit log | Every sign-in and change, with a chain check and CSV download | Admins |
| Account | Change your password; set up or move your authenticator app | Signed-in users |

Every page has an **About this page** box saying what's included and what's left out.

## Key rules

- **Sign-in:** password (12 to 72 characters) plus an authenticator app code. MFA is required for admins and
  available to everyone. Accounts are created only on the server with `add-user.sh`.
- **Roles:** `admin` and `viewer`. An account with no role can sign in but sees nothing.
- **Lockout:** an account locks after 5 failed attempts for 15 minutes (both adjustable within safe limits).
  One address with 20 failures in 15 minutes is slowed down.
- **Viewing without sign-in:** off until an admin adds a network on **Admin > Access**. Browsers on an enabled
  network can see the map, feed, incident details, Coverage and Wall Display. Admin pages, Sources, Settings,
  Access, "Collect now" and CSV downloads always need sign-in. Only private ranges are accepted unless you tick
  a box for a public one; anything wider than /8 (IPv4) or /32 (IPv6) is refused. Every change asks for your
  MFA code again and is audit-logged. `bash access-networks.sh disable-all` turns guest access off from the server.
- **Settings:** five startup values live in `.env`; everything else is stored in the database and changed on
  **Admin > Settings**. See CUSTOMIZING.md.
- **Audit log:** tamper-evident (each entry's hash covers the one before). Check it with `bash verify-audit.sh`.

## Scripts

| Script | Does |
| --- | --- |
| `install-prereqs.sh` | Once, with sudo, on a new server: installs Docker, Compose and Git |
| `setup.sh` | Creates `.env` and the data folders with safe permissions |
| `start.sh` | Builds and starts, prints the web address |
| `stop.sh` | Stops everything (data is kept) |
| `status.sh` | Containers and their recent log lines |
| `update.sh` | Gets the latest version and restarts |
| `add-user.sh` | Add, list, reset, unlock, disable or remove users |
| `open-firewall.sh` | Opens the ports in firewalld or ufw |
| `show-settings.sh` | Lists every database setting |
| `reset-setting.sh NAME` | Puts one setting back to its default |
| `access-networks.sh` | Lists guest networks, or turns one or all off |
| `verify-audit.sh` | Checks the audit log's hash chain |

Install: see **INSTALL.md**. Security: see **SECURITY.md**. Licence: MIT.
