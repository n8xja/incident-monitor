# Installing incident-monitor

These steps assume nothing. Type each command exactly as shown, then press Enter. Lines starting with `#` are
notes; you don't type those.

You need: a Rocky Linux 9 or 10 server (or Ubuntu 22.04 or 24.04), an account on it that can use `sudo`, and
the server's name as people will type it (for example `monitor.example.lan`).

## 1. Get the code

Sign in to the server, then:

```
cd ~
git clone https://github.com/n8xja/incident-monitor.git
cd incident-monitor
```

If `git` isn't installed yet, run step 2 first with this one-off download, then come back:

```
sudo dnf -y install git        # Rocky
sudo apt-get -y install git    # Ubuntu
```

You'll see a new folder called `incident-monitor`. All later commands are run from inside it.

## 2. Install Docker (once per server)

```
sudo bash install-prereqs.sh
```

It checks the system, asks before removing anything that clashes with Docker (on Rocky, Podman's Docker
emulation), installs Docker from Docker's own signed repository, and finishes with a ready/not-ready list.
It never turns SELinux off and never opens firewall ports.

It asks whether to let your user run Docker without `sudo`. The safer answer is **No**: members of that group
can control the whole server. With No, the scripts simply ask for your `sudo` password when needed.

## 3. Set up and name the server

```
bash setup.sh
nano .env
```

In `.env`, change `SERVER_NAME=monitor.example.lan` to your server's name. Leave the rest unless you know you
need to change it. `HTTPS_PORT=10443` is chosen so it won't clash with another tool on port 443. Save with
Ctrl+O, Enter, then exit with Ctrl+X.

## 4. Start

```
bash start.sh
```

The first start downloads and builds the containers, which takes a few minutes. It ends by printing the
address, for example `https://monitor.example.lan:10443`.

## 5. Open the firewall port

```
sudo bash open-firewall.sh
```

This opens the HTTPS port from `.env` (and the HTTP port, if you set one). To close a port later:
`sudo bash open-firewall.sh --close 10443`.

**Important: Docker can bypass the host firewall.** Docker publishes container ports with its own firewall
rules, so the port can be reachable even if firewalld or ufw says it's closed. See "Limiting who can reach
the server" below.

## 6. Create the first admin

```
bash add-user.sh add YOURNAME --role admin
```

Type a password of 12 or more characters, twice. Then open the address in your browser and sign in. As an
admin you'll be asked to set up an authenticator app (Microsoft Authenticator, Google Authenticator,
1Password or similar): scan the code, type the 6-digit number, and **save the 10 recovery codes** it shows
once. Each recovery code lets you sign in one time if you lose your phone.

Other users: `bash add-user.sh add alice --role viewer`. Run `bash add-user.sh` on its own to see every option.

## 7. Finish setup in the browser

Go to **Admin**. The setup checklist lists what's left, for example the contact email that sources require.

## 8. Turn on the sources

1. **Admin > Settings > Collection:** set **Contact email for sources** (for example the address of whoever
   looks after this server). It's sent with every request; the Weather Service requires one. Nothing is
   collected until it's set.
2. **Admin > Sources:** every built-in source starts paused. For each one, open it and press **Test now**.
   After a few seconds the page shows what it found. Zero items can be a normal answer (no calls open, no
   alerts today); a red "Failed" with a reason is not.
3. Press **Resume**. The source is checked on its schedule from then on.
4. Check **Coverage & Sources**: each resumed source should show a recent "Last run" and no problem.

If a source starts failing later (its row turns red after three failures), run
`bash show-source.sh SOURCE_ID` on the server. It prints the source's last runs and the original page it
fetched. Send the error line to whoever maintains this; the page itself may contain personal details, so
don't paste it anywhere public.

## The certificate warning

The first start makes a self-signed certificate, so browsers warn that the connection "isn't private". That's
expected on a private network. To use a certificate from your own certificate authority instead:

1. Get a certificate for exactly the name in `SERVER_NAME`, as `server.crt` (with any intermediate
   certificates after it in the same file) and its key as `server.key`.
2. Copy them in and fix their permissions:

```
sudo cp server.crt server.key certs/
sudo chown 1000:1000 certs/server.crt certs/server.key
sudo chmod 644 certs/server.crt
sudo chmod 600 certs/server.key
bash stop.sh
bash start.sh
```

## Letting a wall screen or office view without signing in

On **Admin > Access**, add a network such as `10.20.30.0/24` (a whole office network) or `10.20.30.15/32` (one
screen), with a name like "Dispatch floor". Enter your MFA code to confirm. Browsers on that network then see
the map without signing in, with a small "Viewing as guest" banner. To switch guest access off from the
server at any time: `bash access-networks.sh disable-all`.

If a load balancer or second proxy sits in front of this server, list its address under **Settings > Access >
Trusted upstream proxies**, or every guest will appear to come from the load balancer.

## Limiting who can reach the server

Because Docker's rules sit in front of firewalld and ufw, use one of these to keep the page off networks that
shouldn't see it:

1. **Listen on one address only.** If the server has an address only staff networks can route to, put it in
   `.env`, for example `LISTEN_ADDRESS=10.10.0.5`, then run `bash start.sh`.
2. **Filter in Docker's own chain.** Docker reads rules from a chain called `DOCKER-USER` before its own. For
   example, on Rocky, to allow only `10.0.0.0/8` to reach port 10443:

```
sudo firewall-cmd --permanent --direct --add-rule ipv4 filter DOCKER-USER 0 -p tcp --dport 8443 ! -s 10.0.0.0/8 -j DROP
sudo firewall-cmd --reload
```

   (Inside Docker's chain the port is the container's port, 8443, whatever `HTTPS_PORT` is.)

## Backups

Back up these together: the `data/` folder, `secrets/audit_key` and `.env`. (`data/raw` holds original source pages, which can contain personal details; you can leave it out of backups.) Without `secrets/audit_key`, the
audit log can't be checked any more. Stop the containers first (`bash stop.sh`) for a clean copy, or copy
while running and accept the last few seconds may be missing.

## Updating

```
bash update.sh
```

This gets the latest version, rebuilds with fresh, patched base images and restarts. Your data and `.env` are
kept. After updating, compare `.env` with `.env.example` and copy across any new lines.

## Checking on it

```
bash status.sh
```

Shows the three containers (all should say `running` or `healthy`) and their recent log lines.

## Reviewing the logs for suspicious activity

- **Admin > Audit log** in the browser, or `bash verify-audit.sh` on the server, which should say every entry
  checks out. Write down the "Latest hash" it prints now and then; if an old entry is later changed, the
  check fails.
- Look for: many `signin.failed` entries for one user or from one address; sign-ins at odd hours or from
  unexpected addresses; `mfa.reset`, `access.network.add` or `setting.change` entries nobody remembers making;
  `mfa.recovery_code_used` when nobody lost a phone.
- Guest visits are recorded only in the proxy's log: `sudo docker compose logs proxy`.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| Docker won't start on Rocky 10: `INVALID_IPV: 'ipv4' is not a valid backend` | `sudo dnf -y install iptables-nft`, then `sudo systemctl restart firewalld` and `sudo systemctl restart docker`. (`install-prereqs.sh` now does this.) |
| Docker won't start: `failed to add jump rules` or `addrtype` | `sudo dnf -y install kernel-modules-extra`, `sudo modprobe xt_addrtype`, `sudo systemctl restart docker`. If modprobe says not found, reboot first. |
| Feed says "Collection is waiting for the contact email" | Admin > Settings > Collection > Contact email for sources. |
| A source test says `isn't one of the configured sources' hosts` | Wait a minute after adding or editing a source, then test again. |
| A source test says `resolves to an internal address` | The address points inside your network; the collector refuses those on purpose. |
| `No .env yet. Run first: bash setup.sh` | Run `bash setup.sh`, edit `.env`, then `bash start.sh`. |
| `Set SERVER_NAME in .env` | Open `.env` with `nano .env` and fill in `SERVER_NAME`. |
| `permission denied while trying to connect to the Docker daemon` | Normal if you chose not to join the docker group; the scripts retry with `sudo`. Type your password when asked. |
| Browser can't connect at all | Check the port is open: `sudo bash open-firewall.sh`. Check the containers: `bash status.sh`. |
| `502 Bad Gateway` right after an update | Wait 30 seconds and refresh; the web container is still starting. If it persists, `bash status.sh` and look at the `web` lines. |
| `port is already allocated` when starting | Another program uses that port. Change `HTTPS_PORT` in `.env` (and `HTTP_PORT` if set), then `bash start.sh`. |
| Proxy log says it can't write `/certs` | Run `bash setup.sh` again; it fixes the folder owner. |
| `Sign-in failed` even with the right password | The account may be locked for 15 minutes. Unlock it: `bash add-user.sh unlock NAME`. |
| Lost phone and recovery codes | On the server: `bash add-user.sh reset-mfa NAME`. They set up MFA again at next sign-in. |
| A setting change locked everyone out | `bash show-settings.sh`, then `bash reset-setting.sh NAME`. |
| Guests see the sign-in page | Check the network on **Admin > Access** is on, and that **Access** shows your browser's address inside it. Behind a load balancer, set Trusted upstream proxies. |
| Web container keeps restarting; log says `Audit key not readable` | Run `bash setup.sh`; it makes `secrets/audit_key` if missing and fixes its owner. If you restored a backup, restore `secrets/audit_key` too. |
| `verify-audit.sh` says an entry "has been changed" | Either the log was edited, or `secrets/audit_key` was replaced. Restore the original key from backup; if it still fails, treat it as a possible intrusion. |
| SELinux denials in `/var/log/audit/audit.log` | The bind mounts use `:z` labels. Run `bash setup.sh` again from inside the project folder; don't move `data/` elsewhere. |
