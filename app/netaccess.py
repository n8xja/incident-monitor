"""Client address detection and the permitted guest networks list."""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass

from app import audit, db, settings
from app.util import iso

PRIVATE_RANGES = [ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.0/8",
    "fc00::/7", "fe80::/10", "::1/128",
)]
MIN_PREFIX = {4: 8, 6: 32}


def _ip(text: str):
    try:
        return ipaddress.ip_address(text.strip())
    except (ValueError, AttributeError):
        return None


def _is_private_addr(addr) -> bool:
    return any(addr in net for net in PRIVATE_RANGES)


def client_ip(peer: str | None, headers) -> str:
    """The browser's address.

    The web container is reachable only from the nginx proxy on an internal Docker network, so the
    direct peer is nginx. nginx appends the address it saw to X-Forwarded-For (overwriting nothing
    a browser could forge on the right-hand side). We read from the right, skipping only addresses
    an admin listed as trusted upstream proxies. A peer that isn't private is never trusted for headers.
    """
    peer_addr = _ip(peer or "")
    if peer_addr is None or not _is_private_addr(peer_addr):
        return str(peer_addr) if peer_addr else ""
    trusted = _trusted_networks()
    xff = [p.strip() for p in (headers.get("x-forwarded-for") or "").split(",") if p.strip()]
    if not xff:
        real = _ip(headers.get("x-real-ip") or "")
        return str(real) if real else str(peer_addr)
    for item in reversed(xff):
        addr = _ip(item)
        if addr is None:
            return ""  # garbage in the chain: treat as unknown, never as a permitted network
        if not any(addr in n for n in trusted):
            return str(addr)
    return ""  # every hop claims to be a trusted proxy: the real browser is unknown


def _trusted_networks():
    raw = settings.get("trusted_proxies") or ""
    return [ipaddress.ip_network(p.strip()) for p in raw.split(",") if p.strip()]


@dataclass
class CheckedNetwork:
    cidr: str
    public: bool
    warnings: list[str]


def check_cidr(text: str) -> CheckedNetwork:
    """Validate a network typed by an admin. Raises ValueError with a plain reason."""
    try:
        net = ipaddress.ip_network((text or "").strip(), strict=False)
    except ValueError:
        raise ValueError("Enter a network like 10.20.30.0/24, or one address like 10.20.30.15/32.") from None
    if net.prefixlen < MIN_PREFIX[net.version]:
        raise ValueError(
            f"That network is too wide. The widest allowed is /{MIN_PREFIX[net.version]} for IPv{net.version}."
        )
    public = not any(net.subnet_of(p) for p in PRIVATE_RANGES if p.version == net.version)
    warnings = []
    for row in list_networks():
        other = ipaddress.ip_network(row["cidr"])
        if other.version == net.version and net.overlaps(other):
            warnings.append(f"Overlaps '{row['name']}' ({row['cidr']}).")
    return CheckedNetwork(str(net), public, warnings)


def check_trusted_against_guests(trusted_value: str) -> None:
    """A trusted proxy inside a permitted guest network would let browsers there claim any address."""
    for part in [p.strip() for p in (trusted_value or "").split(",") if p.strip()]:
        proxy = ipaddress.ip_network(part)
        for row in list_networks():
            guest = ipaddress.ip_network(row["cidr"])
            if guest.version == proxy.version and guest.overlaps(proxy):
                raise ValueError(f"{part} is inside the guest network '{row['name']}'. A trusted proxy can't be on a "
                                 "network allowed to view without sign-in.")


def list_networks() -> list:
    with db.connect("config", readonly=True) as conn:
        return conn.execute("SELECT * FROM anon_networks ORDER BY name").fetchall()


def guest_network_for(ip_text: str) -> str | None:
    """Name of the enabled permitted network containing this address, or None."""
    addr = _ip(ip_text)
    if addr is None:
        return None
    for row in list_networks():
        if not row["enabled"]:
            continue
        net = ipaddress.ip_network(row["cidr"])
        if net.version == addr.version and addr in net:
            return row["name"]
    return None


def _clean_name(name: str) -> str:
    name = (name or "").strip()
    if not 1 <= len(name) <= 60 or any(ord(c) < 32 for c in name):
        raise ValueError("Give the network a name of 1 to 60 characters.")
    return name


def add(name: str, cidr: str, note: str, confirm_public: bool, actor: audit.Actor) -> CheckedNetwork:
    name = _clean_name(name)
    note = (note or "").strip()[:200]
    checked = check_cidr(cidr)
    new_net = ipaddress.ip_network(checked.cidr)
    for proxy in _trusted_networks():
        if proxy.version == new_net.version and proxy.overlaps(new_net):
            raise ValueError(f"That network contains the trusted proxy {proxy}. Remove it from Settings > Access first.")
    if checked.public and not confirm_public:
        raise ValueError("That is a public network. Tick the confirmation box if you really mean to show the map to it.")
    now = iso()
    with db.connect("config") as conn:
        try:
            conn.execute(
                "INSERT INTO anon_networks (name, cidr, enabled, note, public_confirmed, created_by, created_at,"
                " changed_by, changed_at) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?)",
                (name, checked.cidr, note, int(checked.public), actor.account_id, now, actor.account_id, now),
            )
        except Exception as exc:  # sqlite3.IntegrityError
            raise ValueError("A network with that name already exists.") from exc
    audit.record("access.network.add", actor, name=name, cidr=checked.cidr, public=checked.public, note=note)
    return checked


def set_enabled(network_id: int, enabled: bool, actor: audit.Actor) -> bool:
    with db.connect("config") as conn:
        row = conn.execute("SELECT name, cidr, enabled FROM anon_networks WHERE id = ?", (network_id,)).fetchone()
        if not row:
            return False
        conn.execute("UPDATE anon_networks SET enabled = ?, changed_by = ?, changed_at = ? WHERE id = ?",
                     (int(enabled), actor.account_id, iso(), network_id))
    audit.record("access.network.enable" if enabled else "access.network.disable", actor,
                 name=row["name"], cidr=row["cidr"])
    return True


def remove(network_id: int, actor: audit.Actor) -> bool:
    with db.connect("config") as conn:
        row = conn.execute("SELECT name, cidr FROM anon_networks WHERE id = ?", (network_id,)).fetchone()
        if not row:
            return False
        conn.execute("DELETE FROM anon_networks WHERE id = ?", (network_id,))
    audit.record("access.network.remove", actor, name=row["name"], cidr=row["cidr"])
    return True


def disable_all(actor: audit.Actor) -> int:
    with db.connect("config") as conn:
        n = conn.execute("UPDATE anon_networks SET enabled = 0, changed_by = ?, changed_at = ? WHERE enabled = 1",
                         (actor.account_id, iso())).rowcount
    audit.record("access.network.disable_all", actor, count=n)
    return n
