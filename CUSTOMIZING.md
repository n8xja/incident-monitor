# Customizing incident-monitor

There are two kinds of settings.

**1. Startup settings in `.env`.** The containers need these before the database exists. Edit them with
`nano .env`, then run `bash start.sh`. Updates never change your `.env`; after an update, compare it with
`.env.example` for new lines.

| Setting | What it does | Default |
| --- | --- | --- |
| `SERVER_NAME` | The name people type to reach this server. Used for the self-signed certificate. | (you set it) |
| `HTTPS_PORT` | The HTTPS port browsers use. | 10443 |
| `HTTP_PORT` | A plain-HTTP port that only redirects to HTTPS. Blank keeps it off. | blank |
| `LISTEN_ADDRESS` | Listen on one server address only. Blank listens on all. | blank |
| `TZ` | Time zone for container clocks and logs. | America/New_York |

If you change `SERVER_NAME` after the first start, delete `certs/server.crt` and `certs/server.key` so a new
certificate is made, then run `bash start.sh`.

**2. Everything else is stored in the database** and changed by an admin on **Admin > Settings**. Only settings
you change are stored, so improved defaults in later releases reach you automatically. Settings marked 🔒 ask
for your MFA code again. Invalid values are refused with the reason. From the server you can list them with
`bash show-settings.sh` and put one back to its default with `bash reset-setting.sh NAME`.

## Branding files

Put logo or icon files in the `branding/` folder (see `branding/README.md`), then type the file name in the
Logo file or Icon setting.

## Permitted guest networks

Networks allowed to view without signing in are managed on **Admin > Access**, not on the Settings page.
See README.md, "Viewing without sign-in".

## Database settings


### Branding

| Name on the page | Setting name | What it does | Default | Allowed |
| --- | --- | --- | --- | --- |
| Name | `brand_name` | Shown in the header and browser tab. | WV Incident Monitor | up to 60 characters |
| Organization | `brand_org` | Shown under the name. Leave blank to hide. | blank | up to 80 characters |
| Tagline | `brand_tagline` | A short line under the name. | blank | up to 120 characters |
| Footer text | `brand_footer` | Shown at the bottom of every page, above the required notices. | blank | up to 200 characters |
| Logo file | `brand_logo` | A file name in the branding/ folder on the server, e.g. logo.png. Blank shows the icon instead. | blank | a .png, .jpg, .webp or .svg file in branding/ |
| Icon | `brand_icon` | An emoji, or a file name in the branding/ folder. | 🗺 | an emoji or a branding file name |
| Brand colour | `brand_color` | Used for buttons, links and highlights in both themes. | #2f6fdf | a colour like #2f6fdf |
| Starting theme | `theme` | What people see first. Each person can switch; their browser remembers. | dark | auto, light, dark |

### Collection

| Name on the page | Setting name | What it does | Default | Allowed |
| --- | --- | --- | --- | --- |
| Contact email for sources | `fetch_contact` | Sent with every request so source owners can reach you. NWS requires one. Collection waits until this is set. | blank | an email address or blank |
| Largest page to download (MB) | `fetch_max_mb` | Bigger responses are refused. | 5 | 1 to 50 |
| Wait for a source (seconds) | `fetch_timeout_s` | A source slower than this counts as a failed run. | 20 | 5 to 120 |

### Retention

| Name on the page | Setting name | What it does | Default | Allowed |
| --- | --- | --- | --- | --- |
| Keep incidents (days) | `incident_retention_days` | Older incidents are deleted every night. | 7 | 1 to 90 |
| Keep original source pages (hours) | `raw_retention_hours` | For fixing sources. They can contain exact addresses and names, so they're stored where only the collector can see them, and read on the server with show-source.sh. 0 keeps none. | 24 | 0 to 168 |
| Keep source run history (days) | `source_run_retention_days` | Shown on the Coverage page. | 30 | 7 to 365 |
| Keep the audit log and sign-in attempts (days) 🔒 | `audit_retention_days` | Evidence of who did what. At least 90 days. | 365 | 90 to 3650 |

### Display

| Name on the page | Setting name | What it does | Default | Allowed |
| --- | --- | --- | --- | --- |
| Refresh the map every (seconds) | `refresh_seconds` | How often open pages ask for new incidents. | 60 | 15 to 600 |
| "Live" only if data is newer than (minutes) | `live_max_age_min` | Older data is labelled with its age instead. | 10 | 2 to 120 |
| Pop-up alerts for priority | `alert_min_priority` | Incidents at or above this priority (1 to 3) pop up. | 3 | 1 to 3 |
| Wall display cycle (seconds) | `wall_cycle_seconds` | How long the wall view stays on each county group. | 30 | 10 to 600 |

### Map

| Name on the page | Setting name | What it does | Default | Allowed |
| --- | --- | --- | --- | --- |
| Base map credit | `map_tile_attribution` | Shown in the map corner when a tile address is set, e.g. "© OpenStreetMap contributors". Most tile servers require one. | blank | up to 120 characters |
| Base map tile address 🔒 | `map_tile_url` | Blank uses no outside map tiles (county outlines and interstates only). If set, viewers' browsers fetch tiles from that https server, for example an OpenStreetMap tile server you're allowed to use, and the page's security policy allows images from it. | blank | an https address with {z}, {x} and {y} |

### Access

| Name on the page | Setting name | What it does | Default | Allowed |
| --- | --- | --- | --- | --- |
| Trusted upstream proxies 🔒 | `trusted_proxies` | Only if another proxy or load balancer sits in front of this server: list its addresses so guests' real addresses are used. Leave blank otherwise. | blank | addresses or networks, comma separated |

### Sign-in

| Name on the page | Setting name | What it does | Default | Allowed |
| --- | --- | --- | --- | --- |
| Sign out after idle (minutes) 🔒 | `session_idle_min` | Between 5 and 240. | 30 | 5 to 240 |
| Lock an account after failed attempts 🔒 | `lockout_attempts` | Between 3 and 10. | 5 | 3 to 10 |
| Lockout length (minutes) 🔒 | `lockout_min` | Between 5 and 1440. | 15 | 5 to 1440 |

### Errors

| Name on the page | Setting name | What it does | Default | Allowed |
| --- | --- | --- | --- | --- |
| Show error details to signed-in admins 🔒 | `show_tracebacks` | For troubleshooting only. Guests and viewers never see them. | off | on or off |
