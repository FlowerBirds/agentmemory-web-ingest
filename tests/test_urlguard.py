import pytest

from agentmemory_web_ingest.urlguard import BlockedUrl, check_url


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:3111/",
        "http://127.0.0.1/",
        "https://localhost:8787/",
        "http://10.0.0.5/",
        "http://172.16.0.1/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[fd00::1]/",
        "http://[fe80::1]/",
    ],
)
def test_blocked_addresses_are_rejected(url):
    with pytest.raises(BlockedUrl):
        check_url(url)


@pytest.mark.parametrize(
    "url",
    ["file:///etc/passwd", "ftp://example.com/f.xml", "gopher://example.com/"],
)
def test_non_http_schemes_are_rejected(url):
    with pytest.raises(BlockedUrl):
        check_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/post",
        "http://8.8.8.8/",
        "https://sub.domain.example.org/path?q=1",
    ],
)
def test_public_urls_are_accepted(url):
    check_url(url)  # does not raise


def test_missing_host_is_rejected():
    with pytest.raises(BlockedUrl):
        check_url("http:///path")


def test_unparseable_url_is_rejected():
    with pytest.raises(BlockedUrl):
        check_url("not a url at all")


def test_error_message_names_the_address():
    with pytest.raises(BlockedUrl, match="169.254.169.254"):
        check_url("http://169.254.169.254/latest/meta-data/")
