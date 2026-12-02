import pytest

from agentmemory_web_ingest.webapp import WebApp


class FakePipeline:
    def ingest(self, url, slug=None):
        class Report:
            status = "ok"
            title = "The Title"
            summary_written = True
            points_written = 3
            points_dropped = 1
            memory_ids = ["mem_1", "mem_2", "mem_3", "mem_4"]
            error = None
            content_hash = "hash"
            slug = "t"

        return Report()


class FakeStore:
    def __init__(self):
        self.feeds = [
            {
                "url": "https://example.com/f.xml",
                "title": "Example",
                "poll_interval": 1800,
                "etag": None,
                "last_modified": None,
                "last_polled_at": None,
                "failures": 0,
                "disabled": 0,
                "source": "web",
                "removed": 0,
            }
        ]

    def list_feeds(self):
        return list(self.feeds)

    def add_feed(self, url, source="web", title=None):
        self.feeds.append(
            {
                "url": url,
                "title": title,
                "poll_interval": None,
                "etag": None,
                "last_modified": None,
                "last_polled_at": None,
                "failures": 0,
                "disabled": 0,
                "source": source,
                "removed": 0,
            }
        )

    def update_feed(self, url, **fields):
        for feed in self.feeds:
            if feed["url"] == url:
                feed.update(fields)

    def remove_feed(self, url):
        self.feeds = [feed for feed in self.feeds if feed["url"] != url]


@pytest.fixture
def client():
    app = WebApp(
        token="secret-token",
        host="127.0.0.1",
        port=0,
        pipeline=FakePipeline(),
        store=FakeStore(),
    )
    with app.test_client() as test_client:
        yield test_client


def test_unauthenticated_requests_are_rejected(client):
    response = client.get("/feeds")

    assert response.status_code == 401


def test_the_page_requires_a_session(client):
    response = client.get("/")

    assert response.status_code == 401


def test_the_login_form_is_served_without_a_session(client):
    response = client.get("/login")

    assert response.status_code == 200
    assert "Token" in response.text


def test_logging_in_with_the_wrong_token_fails(client):
    response = client.post("/login", data={"token": "wrong"})

    assert response.status_code == 401
    assert "Set-Cookie" not in response.headers


def test_logging_in_with_the_right_token_sets_a_cookie(client):
    response = client.post("/login", data={"token": "secret-token"})

    assert response.status_code == 303
    cookie_header = response.headers["Set-Cookie"]
    assert "HttpOnly" in cookie_header
    assert "SameSite=Strict" in cookie_header


def test_the_cookie_is_not_marked_secure_over_plain_http(client):
    """A Secure cookie over plain HTTP is dropped by the browser."""
    response = client.post("/login", data={"token": "secret-token"})

    assert "Secure" not in response.headers["Set-Cookie"]


def test_the_session_cookie_works_on_a_protected_route(client):
    client.post("/login", data={"token": "secret-token"})

    response = client.get("/feeds")

    assert response.status_code == 200
    assert len(response.json()) == 1


def test_listing_feeds_returns_json(client):
    client.post("/login", data={"token": "secret-token"})

    payload = client.get("/feeds").json()

    assert payload[0]["url"] == "https://example.com/f.xml"
    assert payload[0]["source"] == "web"


def test_adding_a_feed(client):
    client.post("/login", data={"token": "secret-token"})

    response = client.post("/feeds", json={"url": "https://new.example.com/f.xml"})

    assert response.status_code == 201
    assert any(
        feed["url"] == "https://new.example.com/f.xml"
        for feed in client.get("/feeds").json()
    )


def test_adding_a_feed_with_a_bad_url_fails(client):
    client.post("/login", data={"token": "secret-token"})

    response = client.post("/feeds", json={"url": "not-a-url"})

    assert response.status_code == 400


def test_adding_a_feed_without_a_url_fails(client):
    client.post("/login", data={"token": "secret-token"})

    response = client.post("/feeds", json={})

    assert response.status_code == 400


def test_editing_a_feed(client):
    client.post("/login", data={"token": "secret-token"})

    response = client.patch(
        "/feeds/https%3A%2F%2Fexample.com%2Ff.xml", json={"title": "New title"}
    )

    assert response.status_code == 200
    assert client.get("/feeds").json()[0]["title"] == "New title"


def test_editing_a_feed_with_nothing_to_change_fails(client):
    client.post("/login", data={"token": "secret-token"})

    response = client.patch("/feeds/https%3A%2F%2Fexample.com%2Ff.xml", json={})

    assert response.status_code == 400


def test_removing_a_feed(client):
    client.post("/login", data={"token": "secret-token"})

    response = client.delete("/feeds/https%3A%2F%2Fexample.com%2Ff.xml")

    assert response.status_code == 200
    assert client.get("/feeds").json() == []


def test_ingesting_returns_a_report(client):
    client.post("/login", data={"token": "secret-token"})

    response = client.post("/ingest", json={"url": "https://example.com/post"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["points_written"] == 3
    assert payload["points_dropped"] == 1


def test_ingesting_without_a_url_fails(client):
    client.post("/login", data={"token": "secret-token"})

    response = client.post("/ingest", json={})

    assert response.status_code == 400


def test_a_cross_site_post_is_rejected(client):
    client.post("/login", data={"token": "secret-token"})

    response = client.post(
        "/ingest",
        json={"url": "https://example.com/post"},
        headers={"Origin": "https://evil.example.com"},
    )

    assert response.status_code == 403


def test_a_same_origin_post_is_allowed(client):
    client.post("/login", data={"token": "secret-token"})

    response = client.post(
        "/ingest",
        json={"url": "https://example.com/post"},
        headers={"Origin": client.origin},
    )

    assert response.status_code == 200


def test_logging_out_clears_the_session(client):
    client.post("/login", data={"token": "secret-token"})

    client.post("/logout")

    assert client.get("/feeds").status_code == 401


def test_an_unknown_route_is_a_404(client):
    client.post("/login", data={"token": "secret-token"})

    assert client.get("/nope").status_code == 404
