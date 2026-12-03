import httpx
import pytest
import respx

from agentmemory_web_ingest.scheduler import Scheduler


class FakeEntry:
    def __init__(self, link):
        self.link = link
        self.guid = link
        self.title = "T"
        self.published = None


class FakeStore:
    def __init__(self, feeds):
        self._feeds = feeds
        self.imported = None
        self.failures = []
        self.recorded = []
        # The articles the store already knows about, keyed by canonical URL.
        self.known = {}

    def list_feeds(self):
        return list(self._feeds)

    def import_feeds(self, urls):
        self.imported = urls

    def update_feed(self, url, **fields):
        for feed in self._feeds:
            if feed["url"] == url:
                feed.update(fields)

    def record_feed_failure(self, url):
        self.failures.append(url)

    def record_feed_success(self, url, etag, last_modified):
        pass

    def record_article(self, **kwargs):
        self.recorded.append(kwargs)
        self.known[kwargs["canonical_url"]] = kwargs

    def article_is_unchanged(self, url, content_hash):
        known = self.known.get(url)
        return bool(known and known.get("content_hash") == content_hash)

    def get_article(self, url):
        return self.known.get(url)


class FakePipeline:
    def __init__(self):
        self.ingested = []

    def ingest(self, url, slug=None):
        self.ingested.append(url)

        class Report:
            status = "ok"
            title = "T"
            summary_written = True
            points_written = 2
            points_dropped = 0
            memory_ids = ["mem_1"]
            error = None
            content_hash = "hash"

        report = Report()
        report.slug = slug or "t"
        return report


def reader_for(*urls):
    """A feed reader that returns one entry per feed."""

    def read(feed):
        return [FakeEntry(url) for url in urls]

    return read


@pytest.fixture
def settings():
    from agentmemory_web_ingest.config import Settings

    return Settings(
        agentmemory_url="http://127.0.0.1:3111",
        agentmemory_secret="s",
        agentmemory_project="web-knowledge",
        llm_base_url="https://llm.example.com/v1",
        llm_api_key="k",
        llm_model="m",
        llm_timeout=120,
        max_articles_per_cycle=20,
    )


def test_imports_the_configured_feeds_when_asked(settings):
    store = FakeStore([])

    scheduler = Scheduler(
        settings, store, FakePipeline(), feeds=["https://a.example.com/f.xml"]
    )
    scheduler.import_configured_feeds()

    assert store.imported == ["https://a.example.com/f.xml"]


def test_importing_is_a_separate_step(settings):
    """The constructor does not import; the caller decides when."""
    store = FakeStore([])

    Scheduler(settings, store, FakePipeline(), feeds=["https://a.example.com/f.xml"])

    assert store.imported is None


def test_polls_every_subscription(settings):
    store = FakeStore(
        [
            {"url": "https://a.example.com/f.xml", "poll_interval": None},
            {"url": "https://b.example.com/f.xml", "poll_interval": None},
        ]
    )
    pipeline = FakePipeline()

    def reader(feed):
        index = feed["url"].split("//")[1].split(".")[0]
        return [FakeEntry(f"https://example.com/{index}-post")]

    Scheduler(
        settings,
        store,
        pipeline,
        feeds=[],
        feed_reader=reader,
    ).poll_once()

    assert len(pipeline.ingested) == 2


def test_the_same_article_in_two_feeds_is_ingested_once(settings):
    """An article syndicated to two feeds is one article, not two.

    The memories would be written twice, and the second write would supersede
    the first.
    """
    store = FakeStore(
        [
            {"url": "https://a.example.com/f.xml", "poll_interval": None},
            {"url": "https://b.example.com/f.xml", "poll_interval": None},
        ]
    )
    pipeline = FakePipeline()

    Scheduler(
        settings,
        store,
        pipeline,
        feeds=[],
        feed_reader=reader_for("https://example.com/post"),
    ).poll_once()

    assert pipeline.ingested == ["https://example.com/post"]


def test_a_feed_that_is_not_due_is_skipped(settings):
    store = FakeStore([{"url": "https://a.example.com/f.xml", "poll_interval": 3600}])
    pipeline = FakePipeline()

    scheduler = Scheduler(
        settings,
        store,
        pipeline,
        feeds=[],
        feed_reader=reader_for("https://example.com/post"),
    )
    scheduler.poll_once()
    pipeline.ingested.clear()
    scheduler.poll_once()

    assert pipeline.ingested == []


def test_at_most_max_articles_per_cycle_are_ingested(settings):
    feeds = [
        {"url": f"https://example.com/{index}.xml", "poll_interval": None}
        for index in range(30)
    ]
    store = FakeStore(feeds)
    pipeline = FakePipeline()

    from dataclasses import replace

    limited = replace(settings, max_articles_per_cycle=5)
    Scheduler(
        limited,
        store,
        pipeline,
        feeds=[],
        feed_reader=reader_for(
            *[f"https://example.com/post{index}" for index in range(30)]
        ),
    ).poll_once()

    assert len(pipeline.ingested) == 5


def test_a_feed_failure_is_recorded_and_does_not_stop_the_cycle(settings):
    store = FakeStore(
        [
            {"url": "https://a.example.com/f.xml", "poll_interval": None},
            {"url": "https://b.example.com/f.xml", "poll_interval": None},
        ]
    )
    pipeline = FakePipeline()

    def boom(feed):
        raise RuntimeError("feed is down")

    Scheduler(
        settings, store, pipeline, feeds=[], feed_reader=boom
    ).poll_once()

    assert store.failures == [
        "https://a.example.com/f.xml",
        "https://b.example.com/f.xml",
    ]
    assert pipeline.ingested == []


def test_a_successful_article_is_recorded(settings):
    store = FakeStore([{"url": "https://a.example.com/f.xml", "poll_interval": None}])
    pipeline = FakePipeline()

    Scheduler(
        settings,
        store,
        pipeline,
        feeds=[],
        feed_reader=reader_for("https://example.com/post"),
    ).poll_once()

    assert len(store.recorded) == 1
    assert store.recorded[0]["canonical_url"] == "https://example.com/post"
    assert store.recorded[0]["feed_url"] == "https://a.example.com/f.xml"


def test_an_article_that_was_already_ingested_is_skipped(settings):
    """A feed lists the same articles on every poll.

    Without this check every cycle re-reads and re-distils the whole feed —
    an LLM call per article per cycle, forever.
    """
    store = FakeStore([{"url": "https://a.example.com/f.xml", "poll_interval": None}])
    store.known = {
        "https://example.com/post": {
            "canonical_url": "https://example.com/post",
            "status": "ok",
            "content_hash": "the-hash",
        }
    }
    pipeline = FakePipeline()

    Scheduler(
        settings,
        store,
        pipeline,
        feeds=[],
        feed_reader=reader_for("https://example.com/post"),
    ).poll_once()

    assert pipeline.ingested == []
    assert store.recorded == []


def test_an_article_that_was_skipped_as_irrelevant_is_skipped(settings):
    """It was judged not worth keeping. Re-judging it costs an LLM call."""
    store = FakeStore([{"url": "https://a.example.com/f.xml", "poll_interval": None}])
    store.known = {
        "https://example.com/post": {
            "canonical_url": "https://example.com/post",
            "status": "skipped",
            "content_hash": "the-hash",
        }
    }
    pipeline = FakePipeline()

    Scheduler(
        settings,
        store,
        pipeline,
        feeds=[],
        feed_reader=reader_for("https://example.com/post"),
    ).poll_once()

    assert pipeline.ingested == []


def test_a_new_article_is_ingested(settings):
    store = FakeStore([{"url": "https://a.example.com/f.xml", "poll_interval": None}])
    store.known = {
        "https://example.com/old": {
            "canonical_url": "https://example.com/old",
            "status": "ok",
            "content_hash": "the-hash",
        }
    }
    pipeline = FakePipeline()

    Scheduler(
        settings,
        store,
        pipeline,
        feeds=[],
        feed_reader=reader_for("https://example.com/old", "https://example.com/new"),
    ).poll_once()

    assert pipeline.ingested == ["https://example.com/new"]


def test_a_skipped_article_does_not_use_up_the_cycle_quota(settings):
    """A feed of old articles must not starve the new ones.

    The limit is on the work done in a cycle, not on the entries looked at:
    a feed that lists 100 articles of which 99 are already ingested still has
    room for the one that is new.
    """
    store = FakeStore([{"url": "https://a.example.com/f.xml", "poll_interval": None}])
    store.known = {
        f"https://example.com/old{index}": {
            "canonical_url": f"https://example.com/old{index}",
            "status": "ok",
            "content_hash": "the-hash",
        }
        for index in range(30)
    }
    pipeline = FakePipeline()

    Scheduler(
        settings,
        store,
        pipeline,
        feeds=[],
        feed_reader=reader_for(
            *[f"https://example.com/old{index}" for index in range(30)],
            "https://example.com/new",
        ),
    ).poll_once()

    assert pipeline.ingested == ["https://example.com/new"]


@respx.mock
def test_the_scheduler_polls_a_real_xml_feed(settings):
    """The whole subscription path, against a feed served as XML.

    Every real feed is XML, so a fetcher that only accepts `text/html` makes
    the entire subscription feature dead. This drives the real `_read_feed`,
    not a fake reader.

    The host has to resolve, because the fetcher resolves it and checks the
    address before connecting — that is the guard, and it is not stubbed here.
    """
    feed_url = "https://example.com/feed.xml"
    respx.get(feed_url).mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/xml"},
            text="""<?xml version="1.0"?>
            <rss version="2.0"><channel><title>The Feed</title>
              <item>
                <title>An article</title>
                <link>https://example.com/post</link>
                <guid>guid-1</guid>
              </item>
            </channel></rss>""",
        )
    )
    store = FakeStore([{"url": feed_url, "poll_interval": None}])
    pipeline = FakePipeline()

    Scheduler(settings, store, pipeline, feeds=[]).poll_once()

    assert pipeline.ingested == ["https://example.com/post"]
    assert store.failures == []


@respx.mock
def test_a_feed_that_is_not_xml_is_a_failure(settings):
    """A feed URL that serves HTML is a broken feed, and is recorded as one."""
    feed_url = "https://example.com/feed.html"
    respx.get(feed_url).mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text="<html><body>not a feed</body></html>",
        )
    )
    store = FakeStore([{"url": feed_url, "poll_interval": None}])

    Scheduler(settings, store, FakePipeline(), feeds=[]).poll_once()

    assert store.failures == [feed_url]
