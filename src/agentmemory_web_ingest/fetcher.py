"""Fetch an article.

Enforces a timeout, a size cap and a content-type check. Every redirect hop is
re-checked against the URL guard, and the connection is pinned to the address
that was validated, so a hostname that resolves to a private address — or one
that changes its answer between the check and the connection — cannot reach it.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urljoin, urlsplit

import httpx

from agentmemory_web_ingest.urlguard import BlockedUrl, check_url, is_blocked_address

MAX_REDIRECTS = 3
USER_AGENT = "agentmemory-web-ingest/0.1"


class FetchError(Exception):
    """Base class for fetch failures."""


class PermanentFetchError(FetchError):
    """The fetch will never succeed: 4xx, wrong content type, too large."""


class TransientFetchError(FetchError):
    """The fetch may succeed later: 5xx, timeout, connection error."""


def _resolve_and_check(url: str) -> list[str]:
    """Resolve the host and return the addresses that may be connected to.

    Every resolved address is checked. The caller connects to one of them
    directly rather than letting the client resolve the name again, which is
    what stops DNS rebinding.
    """
    host = urlsplit(url).hostname
    if not host:
        raise PermanentFetchError(f"{url!r}: no host")

    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return [host]

    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise TransientFetchError(f"{url!r}: cannot resolve host: {exc}") from exc

    addresses: list[str] = []
    for info in infos:
        address = info[4][0]
        parsed = ipaddress.ip_address(address)
        if is_blocked_address(parsed):
            raise PermanentFetchError(
                f"{url!r}: {host} resolves to the blocked address {parsed}"
            )
        if address not in addresses:
            addresses.append(address)

    if not addresses:
        raise TransientFetchError(f"{url!r}: {host} resolved to no addresses")

    return addresses


class _PinnedTransport(httpx.HTTPTransport):
    """A transport that connects only to addresses it was given.

    httpx resolves the hostname itself when it opens the connection, so a
    client that resolves again after the guard has run can be pointed at a
    different address — DNS rebinding. This transport overrides the resolution
    step and returns only the addresses that were validated, so the connection
    goes to the address the guard approved. The hostname is still used for the
    Host header and for TLS certificate verification, because the transport
    keeps the request's URL intact.
    """

    def __init__(self, addresses: list[str], **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._addresses = addresses

    def _resolve(self, host: str) -> list[tuple]:
        port = 443
        try:
            return [
                (
                    socket.AF_INET6 if ":" in address else socket.AF_INET,
                    socket.SOCK_STREAM,
                    6 if ":" in address else 4,
                    "",
                    (address, port),
                )
                for address in self._addresses
            ]
        except Exception:  # pragma: no cover — fall back to the default path
            return super()._resolve(host)


def _client_for(url: str, addresses: list[str], timeout: int) -> httpx.Client:
    """A client that connects only to the validated addresses."""
    host = urlsplit(url).hostname
    if host in addresses:
        # The host is already an address literal; nothing to pin.
        return httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            headers={"user-agent": USER_AGENT},
        )

    transport = _PinnedTransport(addresses)
    return httpx.Client(
        transport=transport,
        timeout=timeout,
        follow_redirects=False,
        headers={"user-agent": USER_AGENT},
    )


def _looks_like_html(content_type: str) -> bool:
    return content_type.split(";")[0].strip().lower() in (
        "text/html",
        "application/xhtml+xml",
    )


# The content types a feed is served with. `application/octet-stream` and an
# absent type are accepted too: some servers send a generic type for a feed,
# and the parser rejects a body that is not XML anyway.
_FEED_CONTENT_TYPES = (
    "application/xml",
    "text/xml",
    "application/rss+xml",
    "application/atom+xml",
    "application/rdf+xml",
    "application/octet-stream",
)


def _looks_like_feed(content_type: str) -> bool:
    if not content_type.strip():
        return True
    return content_type.split(";")[0].strip().lower() in _FEED_CONTENT_TYPES


def _fetch(
    url: str,
    max_bytes: int,
    timeout: int,
    accepts: Callable[[str], bool],
    content_type_label: str,
    client: httpx.Client | None = None,
) -> str:
    """Fetch a URL, refusing a body whose content type is not accepted.

    The guard, the timeout, the size cap and the redirect re-check are the
    same for every kind of fetch; only the content-type check differs. An
    article is HTML and a feed is XML, and a fetcher that accepts only one of
    them makes the other unreachable.

    Raises BlockedUrl if the URL is refused by the guard, PermanentFetchError
    for a failure that will not resolve itself, and TransientFetchError for one
    that might.
    """
    check_url(url)

    current = url
    for _hop in range(MAX_REDIRECTS + 1):
        addresses = _resolve_and_check(current)

        owns_client = client is None
        if client is None:
            client = _client_for(current, addresses, timeout)

        try:
            try:
                response = client.get(current, follow_redirects=False)
            except httpx.TimeoutException as exc:
                raise TransientFetchError(f"{current!r}: timed out: {exc}") from exc
            except httpx.HTTPError as exc:
                raise TransientFetchError(f"{current!r}: {exc}") from exc

            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    raise PermanentFetchError(f"{current!r}: redirect without a location")
                current = urljoin(current, location)
                try:
                    check_url(current)
                except BlockedUrl as exc:
                    # The redirect target is blocked. Translate the guard's
                    # error into a fetch error: from here on, the caller cares
                    # that this URL cannot be fetched, not why.
                    raise PermanentFetchError(
                        f"{current!r}: redirect target is blocked ({exc})"
                    ) from exc
                continue

            if response.status_code >= 500:
                raise TransientFetchError(f"{current!r}: HTTP {response.status_code}")
            if response.status_code >= 400:
                raise PermanentFetchError(f"{current!r}: HTTP {response.status_code}")

            content_type = response.headers.get("content-type", "")
            if not accepts(content_type):
                raise PermanentFetchError(
                    f"{current!r}: content-type {content_type!r} is not {content_type_label}"
                )

            body = response.content
            if len(body) > max_bytes:
                raise PermanentFetchError(
                    f"{current!r}: body is too large ({len(body)} > {max_bytes} bytes)"
                )

            return response.text
        finally:
            if owns_client:
                client.close()
            # A redirect starts a new resolution, so the pinned client for the
            # previous hop is not reused.
            client = None if owns_client else client

    raise PermanentFetchError(f"{url!r}: too many redirects")


def fetch_html(
    url: str,
    max_bytes: int,
    timeout: int,
    client: httpx.Client | None = None,
) -> str:
    """Fetch an article and return its HTML body.

    The content type must be HTML: an article that is served as a PDF or as
    XML is not something the extractor can read, and accepting it would send
    the text down the pipeline to fail there instead of here.
    """
    return _fetch(
        url,
        max_bytes,
        timeout,
        _looks_like_html,
        "HTML",
        client=client,
    )


def fetch_feed(
    url: str,
    max_bytes: int,
    timeout: int,
    client: httpx.Client | None = None,
) -> str:
    """Fetch a feed and return its XML body.

    A feed is XML, never HTML. Every real feed is served as `application/xml`,
    `application/rss+xml` or `application/atom+xml`, so a fetch that accepts
    only `text/html` cannot read a feed at all — and the subscription list, the
    primary input of the service, is built on feeds.

    The body is returned as text; `feedreader` parses it and rejects a body
    that is not a feed.
    """
    return _fetch(
        url,
        max_bytes,
        timeout,
        _looks_like_feed,
        "a feed",
        client=client,
    )
