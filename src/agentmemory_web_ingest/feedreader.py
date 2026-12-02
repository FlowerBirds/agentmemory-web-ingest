"""Parse RSS and Atom feeds."""

from __future__ import annotations

from dataclasses import dataclass

import feedparser


@dataclass(frozen=True)
class FeedEntry:
    """One item from a feed."""

    title: str
    link: str
    published: str | None
    guid: str


def parse_feed(payload: str | bytes, feed_url: str) -> list[FeedEntry]:
    """Parse a feed into entries.

    A malformed feed yields no entries rather than raising: an unreadable feed
    is handled by the failure path, which counts the failure and disables the
    feed after enough consecutive ones.
    """
    parsed = feedparser.parse(payload)

    entries: list[FeedEntry] = []
    for item in parsed.entries:
        link = (item.get("link") or "").strip()
        if not link:
            continue
        guid = (item.get("id") or item.get("guid") or link).strip()
        published = item.get("published") or item.get("updated")
        entries.append(
            FeedEntry(
                title=(item.get("title") or "").strip(),
                link=link,
                published=published,
                guid=guid,
            )
        )
    return entries
