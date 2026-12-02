"""Guard against fetching addresses on the host's own network.

A manually submitted URL is fetched by the service, which runs on a host with
a reachable agentmemory daemon and a write credential. Without a check the page
would let a request reach the daemon, the cloud metadata endpoint, or any other
internal service.

The check runs on the URL's host *before* the request is made, and again on the
resolved address before the connection is established — a hostname can resolve
to a private address, and a redirect can lead to one. See `fetcher` for how the
connection is pinned to the validated address.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit


class BlockedUrl(Exception):
    """Raised when a URL points at an address the service must not fetch."""


# Names that always mean the local machine. Blocked by name so that the check
# does not depend on the resolver — a hosts file could point "localhost" at
# something else, and "localhost" must never reach the agentmemory daemon.
LOOPBACK_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
    }
)


def is_blocked_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for an address the service must not reach."""
    return (
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    )


def check_url(url: str) -> None:
    """Raise BlockedUrl if the URL must not be fetched.

    Checks the scheme and the host as written. Does not resolve DNS — the
    resolved address is checked by the fetcher before it connects.
    """
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise BlockedUrl(f"{url!r} is not a valid URL: {exc}") from exc

    if parts.scheme not in ("http", "https"):
        raise BlockedUrl(f"{url!r}: only http and https are allowed")

    host = parts.hostname
    if not host:
        raise BlockedUrl(f"{url!r}: no host")

    # "localhost" and its variants always mean the local machine, so they are
    # blocked by name rather than waiting for DNS. A hostname that resolves to
    # a private address is caught by the fetcher after resolution.
    if host.lower().rstrip(".") in LOOPBACK_HOSTNAMES:
        raise BlockedUrl(f"{url!r}: {host} is a loopback name")

    # A bare IP literal can be checked directly.
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return

    if is_blocked_address(address):
        raise BlockedUrl(f"{url!r}: {address} is a private or reserved address")
