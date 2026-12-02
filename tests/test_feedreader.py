import pytest

from agentmemory_web_ingest.feedreader import FeedEntry, parse_feed

RSS = """<?xml version="1.0"?>
<rss version="2.0">
  <channel>
    <title>Example Blog</title>
    <item>
      <title>First post</title>
      <link>https://example.com/first</link>
      <guid>https://example.com/first</guid>
      <pubDate>Mon, 01 Jan 2026 00:00:00 GMT</pubDate>
    </item>
    <item>
      <title>Second post</title>
      <link>https://example.com/second</link>
      <guid>https://example.com/second</guid>
    </item>
  </channel>
</rss>
"""

ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Example Atom</title>
  <entry>
    <title>Atom entry</title>
    <link href="https://example.com/atom-entry"/>
    <id>tag:example.com,2026:1</id>
    <updated>2026-01-01T00:00:00Z</updated>
  </entry>
</feed>
"""


def test_parses_rss_entries():
    entries = parse_feed(RSS, "https://example.com/feed.xml")

    assert len(entries) == 2
    assert isinstance(entries[0], FeedEntry)
    assert entries[0].title == "First post"
    assert entries[0].link == "https://example.com/first"
    assert entries[0].guid == "https://example.com/first"


def test_parses_atom_entries():
    entries = parse_feed(ATOM, "https://example.com/atom.xml")

    assert len(entries) == 1
    assert entries[0].title == "Atom entry"
    assert entries[0].link == "https://example.com/atom-entry"


def test_a_guid_serves_as_the_link_when_there_is_no_link_element():
    """RSS defaults guid's isPermaLink to true, so the guid is the link."""
    feed = RSS.replace("<link>https://example.com/first</link>", "")

    entries = parse_feed(feed, "https://example.com/feed.xml")

    assert entries[0].link == "https://example.com/first"


def test_an_entry_with_neither_link_nor_guid_is_skipped():
    feed = RSS.replace("<link>https://example.com/first</link>", "").replace(
        "<guid>https://example.com/first</guid>", ""
    )

    entries = parse_feed(feed, "https://example.com/feed.xml")

    assert all(entry.link for entry in entries)
    assert len(entries) == 1


def test_the_guid_falls_back_to_the_link():
    feed = RSS.replace("<guid>https://example.com/first</guid>", "")

    entries = parse_feed(feed, "https://example.com/feed.xml")

    assert entries[0].guid == "https://example.com/first"


def test_empty_feed_yields_no_entries():
    empty = '<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>'

    assert parse_feed(empty, "https://example.com/feed.xml") == []


def test_malformed_feed_yields_no_entries():
    assert parse_feed("not xml at all", "https://example.com/feed.xml") == []


def test_the_published_date_is_kept_when_present():
    entries = parse_feed(RSS, "https://example.com/feed.xml")

    assert entries[0].published is not None
