import httpx
import pytest
import respx

from agentmemory_web_ingest.fetcher import (
    PermanentFetchError,
    TransientFetchError,
    fetch_feed,
    fetch_html,
)
from agentmemory_web_ingest.urlguard import BlockedUrl


@respx.mock
def test_fetches_html():
    respx.get("https://example.com/post").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<html><body><p>hello</p></body></html>",
        )
    )

    html = fetch_html("https://example.com/post", max_bytes=5_000_000, timeout=30)

    assert "hello" in html


@respx.mock
def test_non_html_content_type_is_rejected():
    respx.get("https://example.com/f.pdf").mock(        return_value=httpx.Response(
            200, headers={"content-type": "application/pdf"}, content=b"%PDF"
        )
    )

    with pytest.raises(PermanentFetchError, match="content-type"):
        fetch_html("https://example.com/f.pdf", max_bytes=5_000_000, timeout=30)


@respx.mock
def test_body_over_the_size_cap_is_rejected():
    respx.get("https://example.com/big").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html"},
            content=b"x" * 2000,
        )
    )

    with pytest.raises(PermanentFetchError, match="too large"):
        fetch_html("https://example.com/big", max_bytes=1000, timeout=30)


@pytest.mark.parametrize("status", [404, 410, 403])
@respx.mock
def test_permanent_status_codes(status):
    respx.get(f"https://example.com/{status}").mock(
        return_value=httpx.Response(status, headers={"content-type": "text/html"})
    )

    with pytest.raises(PermanentFetchError):
        fetch_html(f"https://example.com/{status}", max_bytes=5_000_000, timeout=30)


@respx.mock
def test_server_error_is_transient():
    respx.get("https://example.com/500").mock(
        return_value=httpx.Response(500, headers={"content-type": "text/html"})
    )

    with pytest.raises(TransientFetchError):
        fetch_html("https://example.com/500", max_bytes=5_000_000, timeout=30)


@respx.mock
def test_connection_error_is_transient():
    respx.get("https://example.com/down").mock(
        side_effect=httpx.ConnectError("connection refused")
    )

    with pytest.raises(TransientFetchError):
        fetch_html("https://example.com/down", max_bytes=5_000_000, timeout=30)


@respx.mock
def test_redirect_to_a_blocked_address_is_refused():
    respx.get("https://example.com/redirect").mock(
        return_value=httpx.Response(
            302, headers={"location": "http://169.254.169.254/latest/meta-data/"}
        )
    )

    with pytest.raises(PermanentFetchError, match="blocked"):
        fetch_html("https://example.com/redirect", max_bytes=5_000_000, timeout=30)


@respx.mock
def test_redirect_to_a_public_address_is_followed():
    respx.get("https://example.com/redirect").mock(
        return_value=httpx.Response(302, headers={"location": "https://example.com/final"})
    )
    respx.get("https://example.com/final").mock(
        return_value=httpx.Response(
            200, headers={"content-type": "text/html"}, text="<p>final</p>"
        )
    )

    html = fetch_html("https://example.com/redirect", max_bytes=5_000_000, timeout=30)

    assert "final" in html


def test_blocked_url_is_refused_before_any_request():
    with pytest.raises(BlockedUrl):
        fetch_html("http://127.0.0.1:3111/", max_bytes=5_000_000, timeout=30)


@respx.mock
def test_a_redirect_chain_longer_than_three_is_refused():
    respx.get("https://example.com/r1").mock(
        return_value=httpx.Response(302, headers={"location": "https://example.com/r2"})
    )
    respx.get("https://example.com/r2").mock(
        return_value=httpx.Response(302, headers={"location": "https://example.com/r3"})
    )
    respx.get("https://example.com/r3").mock(
        return_value=httpx.Response(302, headers={"location": "https://example.com/r4"})
    )
    respx.get("https://example.com/r4").mock(
        return_value=httpx.Response(302, headers={"location": "https://example.com/r5"})
    )

    with pytest.raises(PermanentFetchError, match="redirect"):
        fetch_html("https://example.com/r1", max_bytes=5_000_000, timeout=30)


@respx.mock
def test_a_redirect_without_a_location_is_refused():
    respx.get("https://example.com/redirect").mock(
        return_value=httpx.Response(302)
    )

    with pytest.raises(PermanentFetchError, match="location"):
        fetch_html("https://example.com/redirect", max_bytes=5_000_000, timeout=30)


@respx.mock
def test_a_feed_is_fetched_as_xml():
    """A feed is XML, not HTML, and the fetcher has to accept it.

    Every real feed serves `application/xml`, `application/rss+xml` or
    `application/atom+xml`. A fetcher that only accepts `text/html` cannot
    fetch a feed at all, which is the whole subscription feature.
    """
    respx.get("https://example.com/feed.xml").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/xml"},
            text="<rss><channel><item><title>T</title></item></channel></rss>",
        )
    )

    payload = fetch_feed("https://example.com/feed.xml", max_bytes=5_000_000, timeout=30)

    assert "<rss>" in payload


@respx.mock
def test_an_atom_feed_is_fetched():
    respx.get("https://example.com/atom.xml").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/atom+xml"},
            text="<feed><entry><title>T</title></entry></feed>",
        )
    )

    payload = fetch_feed("https://example.com/atom.xml", max_bytes=5_000_000, timeout=30)

    assert "<feed>" in payload


@respx.mock
def test_a_feed_served_as_text_xml_is_fetched():
    respx.get("https://example.com/feed.xml").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/xml; charset=utf-8"},
            text="<rss></rss>",
        )
    )

    payload = fetch_feed("https://example.com/feed.xml", max_bytes=5_000_000, timeout=30)

    assert "<rss>" in payload


@respx.mock
def test_a_feed_served_as_octet_stream_is_fetched():
    """Some servers send a generic type for a feed. The content is XML."""
    respx.get("https://example.com/feed.xml").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/octet-stream"},
            text="<rss></rss>",
        )
    )

    payload = fetch_feed("https://example.com/feed.xml", max_bytes=5_000_000, timeout=30)

    assert "<rss>" in payload


@respx.mock
def test_fetching_a_feed_still_enforces_the_size_cap():
    respx.get("https://example.com/feed.xml").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/xml"},
            text="<rss>" + "x" * 100 + "</rss>",
        )
    )

    with pytest.raises(PermanentFetchError, match="too large"):
        fetch_feed("https://example.com/feed.xml", max_bytes=50, timeout=30)


@respx.mock
def test_fetching_a_feed_still_refuses_a_blocked_address():
    with pytest.raises(BlockedUrl):
        fetch_feed("http://127.0.0.1/feed.xml", max_bytes=5_000_000, timeout=30)


@respx.mock
def test_an_article_fetch_still_rejects_xml():
    """The article path stays HTML-only. A feed URL is not an article."""
    respx.get("https://example.com/feed.xml").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/xml"},
            text="<rss></rss>",
        )
    )

    with pytest.raises(PermanentFetchError, match="not HTML"):
        fetch_html("https://example.com/feed.xml", max_bytes=5_000_000, timeout=30)
