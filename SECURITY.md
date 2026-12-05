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

**Proxy:** TLS 1.2 and 1.3 only; a certificate generated per installation; HSTS, nosniff,
`X-Frame-Options SAMEORIGIN`, `Referrer-Policy no-referrer`, a strict Content-Security-Policy (no inline
script, `frame-ancestors 'self'`), a restrictive Permissions-Policy and COOP; per-address request and
connection limits with a tighter limit on sign-in; request bodies capped at 64 KB.

**Sign-in**
- No built-in accounts. The first admin is created on the server with a password the installer chooses.
- bcrypt password hashes; passwords 12 to 72 bytes; unknown user names take as long as known ones.
- MFA (authenticator app codes) required for admins and available to all. Codes can't be reused. Ten
  single-use recovery codes are shown once and stored only as hashes.
- Lockout per account and slow-down per address. Sessions expire after 30 idle minutes (5 to 240) and after
  12 hours regardless; a new session token is issued after each sign-in step.
- Cookies are `__Host-`, Secure, HttpOnly and SameSite=Strict. Every form post must come from this site and
  carry a per-session token.
- Changing security settings or the guest-network list asks for the admin's MFA code again.
- Built so single sign-on (Microsoft Entra ID) can be added later: one sign-in module, internal account IDs,
  and room for an external identity on each account.

**Guards built once and used everywhere**
- SQL: parameterized queries only.
- Cross-site scripting: templates escape everything; no HTML is built from data; strict CSP as a backstop.
- Path traversal: one helper for branding files, which are also served sandboxed.
- CSV formula injection: one guard on every download.
- Command injection: no shell commands are built from data.
- Forged client addresses: the app reads the browser's address only from the proxy, from the right-hand end
  of `X-Forwarded-For`, skipping only proxies an admin listed.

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
- **The privacy scan** (next release) is pattern-based and could miss an unusual name format.
- **Source pages change.** A source changing its layout can produce bad results until its parser is fixed.
