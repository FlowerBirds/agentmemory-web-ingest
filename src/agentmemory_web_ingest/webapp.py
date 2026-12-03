"""The web page.

A single page served over HTTP. Every endpoint except the login form requires
a session. The state-changing endpoints also check the Origin header: the
session cookie is SameSite=Strict, so a browser does not attach it to a
cross-site request, and this check is the second line of defence.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from agentmemory_web_ingest.auth import LoginLimiter, SessionStore, check_token
from agentmemory_web_ingest.templates import PAGE, login_page

logger = logging.getLogger(__name__)

COOKIE_NAME = "wid_session"
SESSION_TTL_SECONDS = 3600


class WebApp:
    """The page and its JSON endpoints."""

    def __init__(
        self,
        token: str,
        host: str,
        port: int,
        pipeline: Any,
        store: Any,
    ):
        self.token = token
        self.host = host
        self.port = port
        self.pipeline = pipeline
        self.store = store
        self.sessions = SessionStore(ttl_seconds=SESSION_TTL_SECONDS)
        self.limiter = LoginLimiter()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    # -- lifecycle -------------------------------------------------------

    def serve_forever(self) -> None:
        """Start the server and block."""
        self._server = ThreadingHTTPServer((self.host, self.port), self._make_handler())
        self.port = self._server.server_address[1]
        logger.info("listening on %s:%s", self.host, self.port)
        try:
            self._server.serve_forever()
        finally:
            self._server.server_close()

    def start_background(self) -> int:
        """Start the server on a thread. Returns the port it bound to."""
        self._server = ThreadingHTTPServer((self.host, self.port), self._make_handler())
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()

    def test_client(self) -> TestClient:
        """A client bound to this app, for tests."""
        port = self.start_background()
        return TestClient(f"http://127.0.0.1:{port}")

    # -- request handling ------------------------------------------------

    def _make_handler(self):
        app = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "agentmemory-web-ingest"

            def log_message(self, format: str, *args: Any) -> None:
                logger.debug("%s - %s", self.address_string(), format % args)

            # -- helpers --

            def _session_id(self) -> str | None:
                raw = self.headers.get("Cookie")
                if not raw:
                    return None
                cookie = SimpleCookie()
                try:
                    cookie.load(raw)
                except Exception:  # noqa: BLE001 — a malformed cookie is no cookie
                    return None
                morsel = cookie.get(COOKIE_NAME)
                return morsel.value if morsel else None

            def _is_authenticated(self) -> bool:
                return app.sessions.get(self._session_id()) is not None

            def _client_key(self) -> str:
                return self.client_address[0] if self.client_address else "unknown"

            def _origin_allowed(self) -> bool:
                """Reject a state-changing request from another origin.

                The Origin header carries scheme, host and port. It is
                compared against the request's own Host header, so the check
                holds whatever address and port the server is bound to.
                """
                origin = self.headers.get("Origin")
                if origin is None:
                    # No Origin header: a non-browser client, or a browser that
                    # withheld it. The session cookie check still applies.
                    return True
                host = self.headers.get("Host", "")
                return origin == f"http://{host}" or origin == f"https://{host}"

            def _send(
                self,
                status: HTTPStatus,
                body: bytes,
                content_type: str,
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                for name, value in (extra_headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def _send_json(self, status: HTTPStatus, payload: Any) -> None:
                self._send(
                    status,
                    json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    "application/json; charset=utf-8",
                )

            def _send_html(self, status: HTTPStatus, html: str) -> None:
                self._send(status, html.encode("utf-8"), "text/html; charset=utf-8")

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                if length == 0:
                    return {}
                try:
                    return json.loads(self.rfile.read(length))
                except ValueError:
                    return {}

            def _read_form(self) -> dict[str, str]:
                length = int(self.headers.get("Content-Length") or 0)
                if length == 0:
                    return {}
                parsed = parse_qs(self.rfile.read(length).decode("utf-8"))
                return {key: values[0] for key, values in parsed.items()}

            # -- routes --

            def do_GET(self) -> None:
                path = urlsplit(self.path).path

                if path == "/login":
                    self._send_html(HTTPStatus.OK, login_page())
                    return

                if not self._is_authenticated():
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "not authenticated"})
                    return

                if path == "/":
                    self._send_html(HTTPStatus.OK, PAGE)
                    return

                if path == "/feeds":
                    self._send_json(HTTPStatus.OK, app.store.list_feeds())
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

            def do_POST(self) -> None:
                path = urlsplit(self.path).path

                if path == "/login":
                    self._handle_login()
                    return

                if not self._is_authenticated():
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "not authenticated"})
                    return

                if not self._origin_allowed():
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "origin not allowed"})
                    return

                if path == "/ingest":
                    self._handle_ingest()
                    return

                if path == "/feeds":
                    self._handle_add_feed()
                    return

                if path == "/logout":
                    session_id = self._session_id()
                    if session_id:
                        app.sessions.invalidate(session_id)
                    self._send(
                        HTTPStatus.NO_CONTENT,
                        b"",
                        "application/json",
                        {
                            "Set-Cookie": (
                                f"{COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"
                            )
                        },
                    )
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

            def do_PATCH(self) -> None:
                if not self._is_authenticated():
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "not authenticated"})
                    return
                if not self._origin_allowed():
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "origin not allowed"})
                    return

                path = urlsplit(self.path).path
                if path.startswith("/feeds/"):
                    url = unquote(path[len("/feeds/") :])
                    payload = self._read_json()
                    updates = {
                        key: payload[key] for key in ("title", "poll_interval") if key in payload
                    }
                    if not updates:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "nothing to update"})
                        return
                    app.store.update_feed(url, **updates)
                    self._send_json(HTTPStatus.OK, {"url": url, **updates})
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

            def do_DELETE(self) -> None:
                if not self._is_authenticated():
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "not authenticated"})
                    return
                if not self._origin_allowed():
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "origin not allowed"})
                    return

                path = urlsplit(self.path).path
                if path.startswith("/feeds/"):
                    url = unquote(path[len("/feeds/") :])
                    app.store.remove_feed(url)
                    self._send_json(HTTPStatus.OK, {"url": url, "removed": True})
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

            # -- handlers --

            def _handle_login(self) -> None:
                client = self._client_key()
                delay = app.limiter.delay_for(client)
                if delay:
                    time.sleep(delay)

                form = self._read_form()
                supplied = form.get("token", "")

                if not check_token(app.token, supplied):
                    app.limiter.record_failure(client)
                    self._send_html(
                        HTTPStatus.UNAUTHORIZED,
                        login_page("<p>令牌不正确</p>"),
                    )
                    return

                app.limiter.record_success(client)
                session_id = app.sessions.create()
                cookie = (
                    f"{COOKIE_NAME}={session_id}; Path=/; Max-Age={SESSION_TTL_SECONDS}; "
                    "HttpOnly; SameSite=Strict"
                )
                self.send_response(HTTPStatus.SEE_OTHER)
                self.send_header("Location", "/")
                self.send_header("Set-Cookie", cookie)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def _handle_ingest(self) -> None:
                payload = self._read_json()
                url = payload.get("url", "")
                if not url:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "url is required"})
                    return

                logger.info("an ingest was requested: url=%s", url)
                try:
                    report = app.pipeline.ingest(url)
                except Exception as exc:  # noqa: BLE001 — the report is the contract
                    logger.error("the ingest raised: url=%s error=%s", url, exc)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "url": url,
                            "status": "failed",
                            "error": str(exc),
                            "summary_written": False,
                            "points_written": 0,
                            "points_dropped": 0,
                            "memory_ids": [],
                        },
                    )
                    return

                self._send_json(
                    HTTPStatus.OK,
                    {
                        "url": url,
                        "title": report.title,
                        "status": report.status,
                        "summary_written": report.summary_written,
                        "points_written": report.points_written,
                        "points_dropped": report.points_dropped,
                        "memory_ids": report.memory_ids,
                        "error": report.error,
                    },
                )

            def _handle_add_feed(self) -> None:
                payload = self._read_json()
                url = payload.get("url", "").strip()
                if not url or not url.startswith(("http://", "https://")):
                    self._send_json(
                        HTTPStatus.BAD_REQUEST, {"error": "a http or https url is required"}
                    )
                    return
                app.store.add_feed(url, source="web")
                self._send_json(HTTPStatus.CREATED, {"url": url})

        return Handler


class TestClient:
    """A small HTTP client for testing the app without a real socket."""

    def __init__(self, base_url: str, cookie: str | None = None):
        self.base_url = base_url
        self.cookie = cookie

    @property
    def origin(self) -> str:
        """The Origin header value that matches this client's own requests."""
        return self.base_url

    def _request(self, method: str, path: str, **kwargs: Any):
        import httpx

        headers = dict(kwargs.pop("headers", {}))
        if self.cookie:
            headers["Cookie"] = self.cookie
        response = httpx.request(
            method, f"{self.base_url}{path}", headers=headers, **kwargs
        )
        set_cookie = response.headers.get("set-cookie")
        if set_cookie:
            self.cookie = set_cookie.split(";")[0]
        return response

    def get(self, path: str, **kwargs: Any):
        return self._request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any):
        return self._request("POST", path, **kwargs)

    def patch(self, path: str, **kwargs: Any):
        return self._request("PATCH", path, **kwargs)

    def delete(self, path: str, **kwargs: Any):
        return self._request("DELETE", path, **kwargs)

    def __enter__(self) -> TestClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        pass
