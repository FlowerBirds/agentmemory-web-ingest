"""Poll the subscriptions.

The scheduler decides *what* to ingest and when. It does not own the ingestion
steps themselves — `pipeline` does — so a change to the sequence cannot land
here and miss the web page.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any, Protocol

from agentmemory_web_ingest.config import Settings

logger = logging.getLogger(__name__)


class SchedulerPipeline(Protocol):
    def ingest(self, url: str, slug: str | None = None) -> Any: ...


class Scheduler:
    """Polls the subscription list on each feed's interval."""

    def __init__(
        self,
        settings: Settings,
        store: Any,
        pipeline: SchedulerPipeline,
        feeds: list[str] | None = None,
        feed_reader: Callable[[dict[str, Any]], list[Any]] | None = None,
    ):
        self.settings = settings
        self.store = store
        self.pipeline = pipeline
        self.feeds = feeds or []
        self._next_poll: dict[str, float] = {}
        self._feed_reader = feed_reader or self._read_feed

    def import_configured_feeds(self) -> None:
        """Import the configured feeds into the store.

        The store is authoritative; this only adds feeds that are not already
        there, so an edit made through the page survives a restart.
        """
        if self.feeds:
            self.store.import_feeds(self.feeds)

    def _is_due(self, feed: dict[str, Any], now: float) -> bool:
        next_at = self._next_poll.get(feed["url"])
        if next_at is None:
            return True
        return now >= next_at

    def poll_once(self) -> int:
        """Poll the feeds that are due. Returns the number of articles ingested."""
        now = time.monotonic()
        ingested = 0

        for feed in self.store.list_feeds():
            if not self._is_due(feed, now):
                continue

            interval = feed.get("poll_interval") or self.settings.feed_poll_interval
            self._next_poll[feed["url"]] = now + interval

            if ingested >= self.settings.max_articles_per_cycle:
                break

            try:
                entries = self._feed_reader(feed)
            except Exception as exc:  # noqa: BLE001 — a feed failure is not fatal
                logger.warning("feed %s failed: %s", feed["url"], exc)
                self.store.record_feed_failure(feed["url"])
                continue

            for entry in entries:
                if ingested >= self.settings.max_articles_per_cycle:
                    break
                # A feed lists its recent articles on every poll, so most of
                # what it returns has been seen. The check is on the URL:
                # the article was either ingested or judged not worth
                # keeping, and both are final. Re-reading it would cost an
                # LLM call per article per cycle.
                #
                # A skipped article does not use up the cycle's quota — the
                # limit is on the work done, not on the entries looked at, so
                # a feed full of old articles cannot starve the new ones.
                if self._already_handled(entry.link):
                    continue
                self._ingest_entry(feed, entry)
                ingested += 1

        return ingested

    def _already_handled(self, url: str) -> bool:
        """Whether the store already holds a record for this URL."""
        try:
            known = self.store.get_article(url)
        except Exception as exc:  # noqa: BLE001 — a store failure must not stop the cycle
            logger.warning("could not read the store for %s: %s", url, exc)
            return False
        return known is not None

    def _read_feed(self, feed: dict[str, Any]) -> list[Any]:
        """Fetch and parse one feed. Raises on failure."""
        from agentmemory_web_ingest.feedreader import parse_feed
        from agentmemory_web_ingest.fetcher import fetch_feed

        # A feed is XML. Fetching it with the article fetcher, which accepts
        # only `text/html`, fails on every real feed.
        payload = fetch_feed(
            feed["url"],
            max_bytes=self.settings.max_html_bytes,
            timeout=self.settings.fetch_timeout,
        )
        self.store.record_feed_success(feed["url"], None, None)
        return parse_feed(payload, feed["url"])

    def _ingest_entry(self, feed: dict[str, Any], entry: Any) -> None:
        try:
            report = self.pipeline.ingest(entry.link)
        except Exception as exc:  # noqa: BLE001 — one bad article must not stop the feed
            logger.warning("article %s failed: %s", entry.link, exc)
            return

        if report.status == "skipped":
            # The article was read and judged not worth keeping. It is
            # recorded so the next cycle does not read and distil it again.
            logger.info("article %s skipped: %s", entry.link, report.error)
            self.store.record_article(
                canonical_url=entry.link,
                feed_url=feed["url"],
                title=report.title,
                slug=report.slug,
                content_hash=report.content_hash,
                status=report.status,
                memory_ids=report.memory_ids,
            )
            return

        if report.status != "ok":
            logger.info("article %s skipped: %s", entry.link, report.error)
            return

        self.store.record_article(
            canonical_url=entry.link,
            feed_url=feed["url"],
            title=report.title,
            slug=report.slug,
            content_hash=report.content_hash,
            status=report.status,
            memory_ids=report.memory_ids,
        )

    def run_forever(self, sleep_seconds: float = 1.0) -> None:
        """Poll on a loop. Runs until interrupted."""
        self.import_configured_feeds()
        while True:
            try:
                self.poll_once()
            except Exception as exc:  # noqa: BLE001 — the loop must survive
                logger.exception("poll cycle failed: %s", exc)
            time.sleep(sleep_seconds)
