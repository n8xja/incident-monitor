"""The collector's only way to reach the internet.

Guards, all in one place:
- Only hosts named by a configured source may be fetched (the allowlist), over https unless that source
  explicitly allows plain http.
- The address actually connected to is checked after connecting: private, loopback, link-local and other
  internal addresses are refused. Checking the live socket (not a DNS answer) also defeats DNS tricks.
- Redirects are followed by hand, at most 3, and each hop is checked the same way.
- Size cap and timeout from settings; a User-Agent naming the tool and the contact address (NWS requires it).
- Retries on 429 and 5xx with backoff, honouring Retry-After up to 60 seconds.
"""
from __future__ import annotations

import gzip
import http.client
import io
import ipaddress
import re
import socket
import ssl
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from app import config

USER_AGENT = "incident-monitor/{version} (+https://github.com/n8xja/incident-monitor; {contact})"
MAX_REDIRECTS = 3
MAX_TRIES = 4


class FetchError(Exception):
    """A plain-English reason the fetch failed; safe to show admins."""


@dataclass
class Response:
    url: str
    status: int
    body: bytes
    content_type: str
    location: str = ""

    def text(self) -> str:
        charset = "utf-8"
        ct = self.content_type.lower()
        if "charset=" in ct:
            charset = ct.split("charset=", 1)[1].split(";")[0].strip() or "utf-8"
        try:
            return self.body.decode(charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


def address_allowed(ip_text: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_text.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
                                 or ip.is_reserved or ip.is_unspecified)


def _check_peer(sock: socket.socket, host: str) -> None:
    peer = sock.getpeername()[0]
    if not address_allowed(peer):
        sock.close()
        raise FetchError(f"{host} resolves to an address on a private or internal network; refused.")


class _HTTPS(http.client.HTTPSConnection):
    def connect(self):
        # Connect, check the address reached, and only then start TLS: no handshake is sent to an internal host.
        sock = socket.create_connection((self.host, self.port), self.timeout)
        _check_peer(sock, self.host)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _HTTP(http.client.HTTPConnection):
    def connect(self):
        super().connect()
        _check_peer(self.sock, self.host)


def check_url(url: str, allowed_hosts: set[str], allow_http_hosts: set[str]) -> tuple[str, str, int, str]:
    """Return (scheme, host, port, path+query) or raise FetchError."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in ("https", "http") or not host:
        raise FetchError("Only http(s) addresses can be fetched.")
    if parts.username or parts.password:
        raise FetchError("Addresses with a user name or password aren't allowed.")
    if host.endswith("."):
        raise FetchError("Host names ending in a dot aren't allowed.")
    if host not in allowed_hosts:
        raise FetchError(f"{host} isn't one of the configured sources' hosts.")
    if scheme == "http" and host not in allow_http_hosts:
        raise FetchError(f"{host} must be fetched over https.")
    try:
        ipaddress.ip_address(host)
        raise FetchError("Sources must be named by host name, not by IP address.")
    except ValueError:
        pass
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError:
        raise FetchError("The address has an invalid port.") from None
    if re.search(r"[\x00-\x20\x7f]", url):
        raise FetchError("The address contains spaces or control characters.")
    if port not in (80, 443, 8080, 8443):
        raise FetchError("Only the standard web ports are allowed.")
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return scheme, host, port, path


def fetch(url: str, *, allowed_hosts: set[str], allow_http_hosts: set[str], contact: str,
          max_bytes: int, timeout: float, accept: str = "*/*", deadline: float | None = None) -> Response:
    """deadline: a time.monotonic() value after which the whole fetch (retries and redirects included) gives up.
    Without one, the fetch may take at most three times the timeout."""
    ctx = ssl.create_default_context()
    headers = {"User-Agent": USER_AGENT.format(version=config.VERSION, contact=contact or "no contact set"),
               "Accept": accept, "Accept-Encoding": "gzip", "Connection": "close"}
    deadline = min(deadline or float("inf"), time.monotonic() + 3 * timeout)
    current = url
    for hop in range(MAX_REDIRECTS + 1):
        # Plain http is allowed only for the source's own configured address, never after a redirect.
        scheme, host, port, path = check_url(current, allowed_hosts, allow_http_hosts if hop == 0 else set())
        resp = _request_with_retries(scheme, host, port, path, headers, ctx, max_bytes, timeout, deadline)
        if resp.status in (301, 302, 303, 307, 308):
            location = resp.location
            if not location:
                raise FetchError(f"{host} redirected without saying where.")
            current = urljoin(current, location)
            continue
        if resp.status >= 400:
            raise FetchError(f"{host} answered HTTP {resp.status}.")
        resp.url = current
        return resp
    raise FetchError("Too many redirects.")


def _request_with_retries(scheme, host, port, path, headers, ctx, max_bytes, timeout, deadline) -> Response:
    delay = 2.0
    last: Exception | None = None
    resp = None
    for attempt in range(MAX_TRIES):
        if time.monotonic() >= deadline:
            raise FetchError(f"{host} took too long to answer.")
        try:
            resp, retry_after = _request(scheme, host, port, path, headers, ctx, max_bytes, timeout, deadline)
        except FetchError:
            raise
        except http.client.InvalidURL:
            raise FetchError("The address isn't valid.") from None
        except (OSError, http.client.HTTPException) as exc:
            last = exc
            retry_after = None
            resp = None
        if resp is not None and resp.status != 429 and resp.status < 500:
            return resp
        if attempt == MAX_TRIES - 1:
            break
        wait = min(float(retry_after), 60.0) if retry_after else delay
        if time.monotonic() + wait >= deadline:
            break
        time.sleep(wait)
        delay *= 2
    if resp is not None:
        return resp
    raise FetchError(f"Couldn't reach {host}: {type(last).__name__}.")


def _request(scheme, host, port, path, headers, ctx, max_bytes, timeout, deadline):
    conn = (_HTTPS(host, port, timeout=timeout, context=ctx) if scheme == "https"
            else _HTTP(host, port, timeout=timeout))
    try:
        conn.request("GET", path, headers=headers)
        r = conn.getresponse()
        retry_after = r.getheader("Retry-After")
        if retry_after and not retry_after.strip().isdigit():
            retry_after = None
        if r.status in (301, 302, 303, 307, 308):
            return Response("", r.status, b"", "", r.getheader("Location") or ""), None
        declared = r.getheader("Content-Length")
        if declared and declared.isdigit() and int(declared) > max_bytes:
            raise FetchError(f"{host} sent more than the size limit.")
        # Read in chunks so a server trickling one byte at a time can't hold the collector past the deadline.
        chunks, total = [], 0
        while True:
            if time.monotonic() >= deadline:
                raise FetchError(f"{host} took too long to send its answer.")
            chunk = r.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise FetchError(f"{host} sent more than the size limit.")
            chunks.append(chunk)
        body = b"".join(chunks)
        if (r.getheader("Content-Encoding") or "").lower() == "gzip":
            body = _gunzip_capped(body, max_bytes)
        return Response("", r.status, body, r.getheader("Content-Type") or ""), retry_after
    finally:
        conn.close()


def _gunzip_capped(data: bytes, max_bytes: int) -> bytes:
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as gz:
        out = gz.read(max_bytes + 1)
    if len(out) > max_bytes:
        raise FetchError("The unpacked response is larger than the size limit.")
    return out
