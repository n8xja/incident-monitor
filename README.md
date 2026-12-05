# incident-monitor

A self-hosted map and feed of public-safety incidents (crashes, fires, weather alerts, missing-person alerts),
collected from public sources, with personal details removed before anything is stored. It ships configured
for West Virginia.

It runs on your own Linux server in Docker. Only the collector container talks to the internet; the web app
only shows what was stored.

> **Release status.** This release collects from the sources and shows them as a feed. The map arrives in
> the next release. Sources start paused until an admin tests and resumes each one (see SOURCES.md).

Not an emergency service and not affiliated with any agency. In an emergency, call 911.

## Pages

| Page | Shows | Who |
| --- | --- | --- |
| Map & Feed | Open incidents first, then newest, with filters for time window, county, type and priority; CSV download (signed-in users only). The map arrives next release. | Signed-in users, and guests on permitted networks |
| Incident detail | Every report merged into one incident, with source links | Same |
| Coverage & Sources | The collector's status, each source's last run, failures, and counties without a live 911 source | Same; "Collect fresh data now" is admin-only |
| Admin > Sources | Add, test, pause, resume, edit and retire sources | Admins |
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
- **Sources and privacy:** see SOURCES.md. House numbers become "N00 block of"; names, phone numbers and medical
  details are removed; sensitive calls show only a generic label and the town; news headlines and alert
  wording are never stored. Anything that still looks like it holds personal details is held back entirely.
  Places are a town or county centre from a built-in list; no address is sent anywhere.
- **Collection:** only the collector container reaches the internet, and only the hosts of configured sources,
  never addresses on your own network. It waits until a contact email is set (Settings > Collection).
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
| `show-incident.sh NUMBER` | Everything stored about one incident and its reports |
| `show-source.sh ID` | A source's settings, last 10 runs and the newest original page kept |

Install: see **INSTALL.md**. Sources: see **SOURCES.md**. Security: see **SECURITY.md**. Licence: MIT.
