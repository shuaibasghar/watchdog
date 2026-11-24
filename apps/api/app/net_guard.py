"""The only way the API may fetch an address that a user (or a name derived from one) can influence.

A server that fetches URLs can be turned against its own network: a name that resolves to 169.254.169.254 (the cloud
metadata service), 127.0.0.1 or 10.x.x.x makes the API read things only it can reach. So before anything is fetched:

- only https, on the default port, with no user name or password in the address;
- the name is resolved HERE and every address must be a public one. One private address among the answers is enough to
  refuse (a name that answers with a public and a private address is how rebinding tricks start);
- the connection is made to the address that was checked, not to the name again, so the answer cannot change between
  the check and the connect (the name still goes in the Host header and in TLS, so the certificate is still checked);
- redirects are followed by hand, a few at most, and each target goes through all of the above again;
- the reply is read up to a size limit and the whole fetch has a deadline.

The calls to the outside that exist today go to fixed public services; this is here so the next one cannot forget it.
"""

import ipaddress
import json
import socket
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

MAX_REDIRECTS = 3
MAX_BYTES = 1_000_000
DEADLINE_SEC = 10.0
USER_AGENT = "WatchDog-API/0.1"

Resolver = Callable[[str], list[str]]


class UnsafeAddress(Exception):
    """The address must not be fetched. The message says why, without echoing the address."""


def is_public_ip(value: str) -> bool:
    """True only for an address on the public internet."""
    try:
        ip = ipaddress.ip_address(value.split("%", 1)[0])  # an IPv6 zone id ("fe80::1%eth0") is not part of the address
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        # ::ffff:10.0.0.1 and the 6to4 / NAT64 forms carry an IPv4 address inside; judge that one.
        if ip.ipv4_mapped is not None:
            return is_public_ip(str(ip.ipv4_mapped))
        if ip.sixtofour is not None:
            return is_public_ip(str(ip.sixtofour)) and ip.is_global
        embedded = ipaddress.ip_address(int(ip) & 0xFFFFFFFF) if ip in ipaddress.ip_network("64:ff9b::/96") else None
        if embedded is not None:
            return is_public_ip(str(embedded))
    return ip.is_global and not ip.is_multicast


def system_resolver(host: str) -> list[str]:
    try:
        return sorted({info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)})
    except (socket.gaierror, UnicodeError, OSError) as exc:
        raise UnsafeAddress("the name does not resolve") from exc


def public_addresses(host: str, resolver: Resolver = system_resolver) -> list[str]:
    """The addresses of `host`, all of them public, or UnsafeAddress."""
    host = host.strip().rstrip(".").lower()
    if not host or len(host) > 253:
        raise UnsafeAddress("no host")
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        addresses = resolver(host)
    else:
        addresses = [str(literal)]
    if not addresses:
        raise UnsafeAddress("the name does not resolve")
    if not all(is_public_ip(a) for a in addresses):
        raise UnsafeAddress("the name points to an address that is not on the public internet")
    return addresses


def _check_url(url: str, resolver: Resolver) -> tuple[str, str, str]:
    """(host, path with query, address to connect to) for an address that may be fetched."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise UnsafeAddress("not a valid address") from exc
    if parts.scheme != "https":
        raise UnsafeAddress("only https addresses are fetched")
    if parts.username is not None or parts.password is not None:
        raise UnsafeAddress("an address with a user name is not fetched")
    if port not in (None, 443):
        raise UnsafeAddress("only the default port is used")
    if not parts.hostname:
        raise UnsafeAddress("no host")
    address = public_addresses(parts.hostname, resolver)[0]
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return parts.hostname, path, address


def fetch_json(
    url: str,
    *,
    resolver: Resolver = system_resolver,
    transport: httpx.BaseTransport | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[int, Any]:
    """GET a public https address and return (status, parsed JSON or None). Raises UnsafeAddress, or httpx.HTTPError for
    a network problem. A reply that is too big, too slow or not JSON gives None for the body, never a partial one."""
    started = clock()
    current = url
    with httpx.Client(transport=transport, timeout=DEADLINE_SEC, trust_env=False, follow_redirects=False) as client:
        for _ in range(MAX_REDIRECTS + 1):
            host, path, address = _check_url(current, resolver)
            # Connect to the checked address, keep the name for the Host header and for TLS.
            target = f"https://[{address}]{path}" if ":" in address else f"https://{address}{path}"
            headers = {"Host": host, "User-Agent": USER_AGENT, "Accept": "application/rdap+json, application/json"}
            with client.stream("GET", target, headers=headers, extensions={"sni_hostname": host}) as response:
                if response.is_redirect and response.headers.get("location"):
                    current = urljoin(current, response.headers["location"])
                    continue
                body = bytearray()
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES or clock() - started > DEADLINE_SEC:
                        return response.status_code, None
                if clock() - started > DEADLINE_SEC:
                    return response.status_code, None
                try:
                    return response.status_code, json.loads(bytes(body)) if body else None
                except ValueError:
                    return response.status_code, None
    raise UnsafeAddress("too many redirects")
