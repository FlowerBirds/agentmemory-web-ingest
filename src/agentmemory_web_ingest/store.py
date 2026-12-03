"""The local store.

SQLite, one file. Holds the subscription list and the records of the feed
articles that have been ingested. Manually submitted URLs are not recorded —
agentmemory is the durable store for those.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS feeds (
    url            TEXT PRIMARY KEY,
    title          TEXT,
    poll_interval  INTEGER,
    etag           TEXT,
    last_modified  TEXT,
    last_polled_at TEXT,
    failures       INTEGER NOT NULL DEFAULT 0,
    disabled       INTEGER NOT NULL DEFAULT 0,
    source         TEXT NOT NULL DEFAULT 'web',
    removed        INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS articles (
    canonical_url TEXT PRIMARY KEY,
    feed_url      TEXT,
    title         TEXT,
    slug          TEXT,
    content_hash  TEXT,
    ingested_at   TEXT,
    status        TEXT,
    memory_ids    TEXT,
    error         TEXT
);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


class Store:
    """The subscription list and the article records."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # `check_same_thread=False` because the web page serves each request on
        # its own thread: `ThreadingHTTPServer` runs a handler per request, so
        # the connection opened here is used from worker threads. SQLite
        # refuses that by default.
        #
        # The lock is what makes the sharing safe. One connection shared
        # between threads serialises its own statements internally, but the
        # reads here build a result and the writes here commit, and two
        # threads interleaving those on one connection can interleave the
        # statements inside a transaction. The lock keeps each operation
        # whole.
        self._connection = sqlite3.connect(self.path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._connection.executescript(SCHEMA)
        self._connection.commit()

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- feeds ------------------------------------------------------------

    def add_feed(
        self, url: str, source: str = "web", title: str | None = None
    ) -> None:
        """Add a subscription. Idempotent: an existing row is left alone.

        A tombstoned row is revived, keeping its polling state.
        """
        with self._lock:
            self._connection.execute(
                """
                INSERT INTO feeds (url, title, source, removed)
                VALUES (?, ?, ?, 0)
                ON CONFLICT(url) DO UPDATE SET removed = 0
                """,
                (url, title, source),
            )
            self._connection.commit()

    def import_feeds(self, urls: list[str]) -> None:
        """Import subscriptions from the configuration file.

        A feed already in the table is left untouched, so an edit made through
        the page survives a restart. A tombstoned feed is not re-imported.
        """
        with self._lock:
            for url in urls:
                row = self._connection.execute(
                    "SELECT removed FROM feeds WHERE url = ?", (url,)
                ).fetchone()
                if row is None:
                    self._connection.execute(
                        "INSERT INTO feeds (url, source, removed) VALUES (?, 'config', 0)",
                        (url,),
                    )
                elif row["removed"]:
                    continue
            self._connection.commit()

    def remove_feed(self, url: str) -> None:
        """Remove a subscription by tombstoning it.

        The row stays so that the startup import does not re-add it. The
        articles it produced are untouched.
        """
        with self._lock:
            self._connection.execute(
                "UPDATE feeds SET removed = 1 WHERE url = ?", (url,)
            )
            self._connection.commit()

    def is_removed(self, url: str) -> bool:
        with self._lock:
            row = self._connection.execute(
                "SELECT removed FROM feeds WHERE url = ?", (url,)
            ).fetchone()
        return bool(row and row["removed"])

    def update_feed(self, url: str, **fields: Any) -> None:
        """Update a feed's fields. Only the given columns are changed."""
        allowed = {
            "title",
            "poll_interval",
            "etag",
            "last_modified",
            "last_polled_at",
            "failures",
            "disabled",
            "source",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        assignments = ", ".join(f"{key} = ?" for key in updates)
        with self._lock:
            self._connection.execute(
                f"UPDATE feeds SET {assignments} WHERE url = ?",
                (*updates.values(), url),
            )
            self._connection.commit()

    def list_feeds(self) -> list[dict[str, Any]]:
        """The active subscriptions: not removed and not disabled."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM feeds WHERE removed = 0 AND disabled = 0 ORDER BY url"
            ).fetchall()
        return [dict(row) for row in rows]

    def list_all_feeds(self) -> list[dict[str, Any]]:
        """Every feed row that is not tombstoned, disabled ones included."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM feeds WHERE removed = 0 ORDER BY url"
            ).fetchall()
        return [dict(row) for row in rows]

    def record_feed_failure(self, url: str) -> None:
        with self._lock:
            self._connection.execute(
                "UPDATE feeds SET failures = failures + 1 WHERE url = ?", (url,)
            )
            self._connection.commit()

    def record_feed_success(
        self, url: str, etag: str | None, last_modified: str | None
    ) -> None:
        with self._lock:
            self._connection.execute(
                """
                UPDATE feeds
                   SET failures = 0, etag = ?, last_modified = ?, last_polled_at = ?
                 WHERE url = ?
                """,
                (etag, last_modified, _now(), url),
            )
            self._connection.commit()

    # -- articles ---------------------------------------------------------

    def record_article(
        self,
        canonical_url: str,
        feed_url: str | None,
        title: str | None,
        slug: str | None,
        content_hash: str | None,
        status: str,
        memory_ids: list[str],
        error: str | None = None,
    ) -> None:
        with self._lock:
            self._connection.execute(
                """
                INSERT INTO articles
                    (canonical_url, feed_url, title, slug, content_hash,
                     ingested_at, status, memory_ids, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(canonical_url) DO UPDATE SET
                    feed_url = excluded.feed_url,
                    title = excluded.title,
                    slug = excluded.slug,
                    content_hash = excluded.content_hash,
                    ingested_at = excluded.ingested_at,
                    status = excluded.status,
                    memory_ids = excluded.memory_ids,
                    error = excluded.error
                """,
                (
                    canonical_url,
                    feed_url,
                    title,
                    slug,
                    content_hash,
                    _now(),
                    status,
                    json.dumps(memory_ids),
                    error,
                ),
            )
            self._connection.commit()

    def get_article(self, canonical_url: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM articles WHERE canonical_url = ?", (canonical_url,)
            ).fetchone()
        if row is None:
            return None
        record = dict(row)
        record["memory_ids"] = json.loads(record["memory_ids"] or "[]")
        return record

    def article_is_unchanged(self, canonical_url: str, content_hash: str) -> bool:
        with self._lock:
            row = self._connection.execute(
                "SELECT content_hash FROM articles WHERE canonical_url = ?",
                (canonical_url,),
            ).fetchone()
        if row is None:
            return False
        return row["content_hash"] == content_hash

    def article_counts(self) -> dict[str, int]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT status, COUNT(*) AS total FROM articles GROUP BY status"
            ).fetchall()
        counts = {"total": 0, "ok": 0, "failed": 0}
        for row in rows:
            counts["total"] += row["total"]
            if row["status"] in counts:
                counts[row["status"]] += row["total"]
        return counts
