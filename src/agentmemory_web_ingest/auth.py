"""Authentication for the web page.

The page writes memories and edits the subscription list, so access to it is
access to the operator's knowledge base. The token is the access control; the
bind address is only a second line of defence.
"""

from __future__ import annotations

import hmac
import secrets
import threading
import time


def check_token(expected: str, supplied: str) -> bool:
    """Compare a supplied token against the configured one, in constant time."""
    if not expected:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8"))


def generate_token() -> str:
    """Generate a token: 32 bytes of randomness, hex-encoded."""
    return secrets.token_hex(32)


class SessionStore:
    """In-memory sessions.

    Sessions are not persisted: a restart invalidates them, and the token
    itself is already the credential. Putting a second credential on disk
    would be a needless risk.
    """

    def __init__(self, ttl_seconds: int = 3600):
        self.ttl_seconds = ttl_seconds
        self._sessions: dict[str, float] = {}
        self._lock = threading.Lock()

    def create(self) -> str:
        """Create a session and return its id."""
        session_id = secrets.token_urlsafe(32)
        with self._lock:
            self._sessions[session_id] = time.monotonic()
        return session_id

    def get(self, session_id: str | None) -> float | None:
        """Return the session's last-activity time, sliding it forward.

        The session expires when the time since its last activity exceeds the
        ttl. Sliding the timestamp forward on every use keeps a page that is
        being worked in alive, while an abandoned browser session does not
        live forever.
        """
        if not session_id:
            return None
        now = time.monotonic()
        with self._lock:
            last_activity = self._sessions.get(session_id)
            if last_activity is None or now - last_activity > self.ttl_seconds:
                self._sessions.pop(session_id, None)
                return None
            self._sessions[session_id] = now
            return now

    def invalidate(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)


class LoginLimiter:
    """Slows down repeated failed login attempts from one client.

    The token is 32 bytes of randomness and is not guessable in any practical
    sense. The limiter exists so that a misconfigured weak token does not
    become a vulnerability.
    """

    def __init__(self, threshold: int = 5, base_delay: float = 0.5):
        self.threshold = threshold
        self.base_delay = base_delay
        self._failures: dict[str, int] = {}
        self._lock = threading.Lock()

    def record_failure(self, client: str) -> None:
        with self._lock:
            self._failures[client] = self._failures.get(client, 0) + 1

    def record_success(self, client: str) -> None:
        with self._lock:
            self._failures.pop(client, None)

    def delay_for(self, client: str) -> float:
        """The delay to apply before serving this client's request."""
        with self._lock:
            failures = self._failures.get(client, 0)
        if failures < self.threshold:
            return 0.0
        return self.base_delay * (failures - self.threshold + 1)
