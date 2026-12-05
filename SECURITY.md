# Security

## Reporting a vulnerability

Please report security problems privately through GitHub: on this repository, open the **Security** tab and
choose **Report a vulnerability**. Don't open a public issue.

We'll acknowledge within 5 working days, keep you informed, and agree a disclosure date with you. Serious
issues (critical, high, or actively exploited) get a GitHub Security Advisory with a CVE request.

**Good-faith testing is welcome.** If you test your own installation, avoid harming other people's data or
service, and report what you find privately, we won't pursue legal action against you.

## Supported versions

Only the latest release gets fixes. Install fixes with `bash update.sh`.

## How it's built to be safe

This project follows CISA's Secure by Design principles: secure by default, no default passwords, whole classes
of vulnerability closed in one place, easy updates, and logging on by default.

**Threat model.** A web app on a private network used by staff, showing data scraped from public websites.
The main risks are hostile content arriving from those websites, leaks of personal details about people in
incidents, stolen passwords, and someone on the network pretending to be on a permitted guest network.

**Containers**
- Three containers: `proxy` (nginx), `web` (FastAPI), `collector`. Only the proxy publishes a port.
- The web app sits on an internal Docker network with no route to the internet. Only the collector has
  outbound access.
- The collector never sees the accounts and settings databases or the audit key: it mounts only
  `data/incidents`, a read-only settings snapshot (`data/shared`) and the "collect now" flag folder.
- All run as user 1000, never root, with read-only root filesystems, every Linux capability dropped and
  `no-new-privileges`. Bind mounts carry SELinux labels (`:z`).
- `data/` and `certs/` are mode 700; `.env` is mode 600.

**Proxy and headers:** TLS 1.2 and 1.3 only; a certificate generated per installation; HSTS, nosniff,
`X-Frame-Options SAMEORIGIN`, `Referrer-Policy no-referrer`, a restrictive Permissions-Policy and COOP from
nginx. The Content-Security-Policy comes from the app on every response (no inline script or style,
`connect-src 'self'`, `frame-ancestors 'self'`), so that it can allow exactly one map tile server's https
address when an admin sets one, and nothing else. Pages nginx makes itself (error pages, a 502 during a
restart) get a strict fallback policy, so no response goes out without one. Per-address request and
connection limits with a tighter limit on sign-in; request bodies capped at 64 KB.

**Sign-in**
- No built-in accounts. The first admin is created on the server with a password the installer chooses.
- bcrypt password hashes; passwords 12 to 72 bytes; unknown user names take as long as known ones.
- MFA (authenticator app codes) required for admins and available to all. Codes can't be reused. Ten
  single-use recovery codes are shown once and stored only as hashes.
- Lockout per account and slow-down per address. Sessions expire after 30 idle minutes (5 to 240) and after
  12 hours regardless; a new session token is issued after each sign-in step. The map's background updates
  don't count as activity, so an unattended signed-in screen still times out.
- Cookies are `__Host-`, Secure, HttpOnly and SameSite=Strict. Every form post must come from this site and
  carry a per-session token.
- Changing security settings or the guest-network list asks for the admin's MFA code again.
- Built so single sign-on (Microsoft Entra ID) can be added later: one sign-in module, internal account IDs,
  and room for an external identity on each account.

**The map page** inserts every piece of incident data as plain text through one helper; the only markup it
parses is its own fixed icon artwork (a test checks this). Leaflet and the map outlines are bundled, so viewers'
browsers contact only this server (plus the tile server, if an admin sets one). `/api/incidents` gives guests
the same fields as the map shows them, never item links; it sends no street for sensitive or medical
incidents, and names only the sources the listed incidents came from. The tile credit is escaped before
Leaflet sees it.

**Guards built once and used everywhere**
- SQL: parameterized queries only.
- Cross-site scripting: templates escape everything; no HTML is built from data; strict CSP as a backstop.
- Path traversal: one helper for branding files, which are also served sandboxed.
- CSV formula injection: one guard on every download.
- Command injection: no shell commands are built from data.
- Forged client addresses: the app reads the browser's address only from the proxy, from the right-hand end
  of `X-Forwarded-For`, skipping only proxies an admin listed.

**Collecting from public websites.** Everything fetched is treated as hostile input.
- One fetch client: only the hosts of configured sources; https unless an admin ticks "Allow plain http" for
  that source; standard ports only; at most 3 redirects, each checked; size and time limits. After connecting it
  checks the address it actually reached and refuses private, loopback, link-local and other internal
  addresses, which also defeats DNS tricks.
- XML is parsed with `defusedxml` (no entities, no DTDs). Pages that no longer match their parser fail loudly
  rather than producing wrong data.
- Privacy rules (SOURCES.md) run before anything is stored, and a final scan holds back any item that still
  looks like it contains a name, house number, phone number or medical detail.
- Original pages are kept only for the "Keep original source pages" setting (24 hours by default) for fixing
  parsers. They can contain exact addresses and names, so they're stored in `data/raw`, which is mounted only
  into the collector, and read on the server with `show-source.sh`. No web page shows them.
- Every fetch has an overall time limit, and each source's whole run has a time budget, so one slow or
  trickling site can't stall the others. TLS is started only after the address reached has been checked.
- A source test counts only if the collector tested exactly the configuration the admin asked to test, and the
  time is taken from the web app's own clock. The test request itself is recorded in the settings database,
  which the collector can't write.
- Source error details are shown to admins only; guests and viewers see "Last run failed".
- Adding or editing a source needs an admin with a fresh MFA code, is audit-logged, and pauses the source until
  a test passes. Addresses on your own network and local host names are refused.

**Evidence of intrusion.** Sign-ins, failures, lockouts, MFA changes, account, role, setting and guest-network
changes, exports and "Collect now" are written to an audit log, kept 365 days by default (at least 90). Each
entry is signed with HMAC-SHA256 over the previous entry's signature, using a key kept outside `data/`
(`secrets/audit_key`, readable only by the web container). `bash verify-audit.sh` checks it. Failed sign-ins
for names that aren't accounts are recorded as `unknown:` plus a short hash, so a password typed into the
name box is never kept.

**Admin pages** need an admin account with MFA *and* a session that passed an MFA challenge. Changing a
user's roles signs them out. Turning on MFA asks for the account password first.

## Accepted trade-offs and known limitations

- **Viewing without sign-in.** Admins can let browsers on listed networks view the map without signing in.
  Anyone on such a network, including a compromised device, can see the incident feed, and guest views are
  recorded only in the proxy's log by address. This is off until an admin adds a network, the data shown is
  already-public information with personal details removed, and admin functions always need sign-in. Because
  the list lives in the database, the web app (not nginx) enforces it.
- **The audit log is tamper-evident, not tamper-proof.** Someone with root on the server can read the key and
  rebuild the chain, and deleting the newest entries isn't detected on its own. Recording the latest hash from
  `verify-audit.sh` somewhere else lets you detect both.
- **Docker publishes ports past the host firewall.** Use `LISTEN_ADDRESS` or a `DOCKER-USER` rule (INSTALL.md)
  to limit who can reach the server.
- **Lockout can be abused.** Anyone who knows a user name can keep that account locked by failing sign-in
  five times every 15 minutes. Unlock with `add-user.sh unlock NAME`. Planned: lock per account and address.
- **First MFA enrolment.** After `add-user.sh add` or `reset-mfa`, whoever first signs in with the password
  sets up the authenticator. Give new passwords to people directly. Planned: a one-time enrolment code.
- **Host names.** The proxy answers to any host name, so people can use the server's IP address. Cross-site
  form posts are still blocked by the browser's `Sec-Fetch-Site` header and per-session tokens.
- **The proxy container has outbound internet access**, because Docker can't publish a port from an internal
  network. It makes no outbound connections itself. A `DOCKER-USER` rule can block it if you want.
- **Supply chain.** Python packages and base images are pinned by version, not yet by hash or digest.
- **Behind a load balancer,** nginx's per-address rate limits see the load balancer's address, not each browser's.
- **MFA secrets** are stored in `data/accounts.db` (mode 600 inside a mode 700 folder). Protect server backups.
- **Proxy logs** rotate by size (10 files of 20 MB), not by days.
- **Passkeys** (WebAuthn) aren't available yet; authenticator app codes are the current MFA method.
- **What can still carry source text:** street names (as "N00 block of" or intersections) and agency names in
  911 summaries. Call-type labels are shown only if every word is known call-type vocabulary; towns only if
  they're on the built-in place list. The privacy scan is pattern-based and could miss an unusual name format.
- **Article links** are kept so signed-in users can read the original story. A news site's link can contain
  headline words, so links are hidden from guests and left out of CSV downloads.
- **Source pages change.** A source changing its layout can produce bad results until its parser is fixed.
