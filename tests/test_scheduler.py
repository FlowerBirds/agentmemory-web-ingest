import pytest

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

    def article_is_unchanged(self, url, content_hash):
        return False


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

    Scheduler(
        settings,
        store,
        pipeline,
        feeds=[],
        feed_reader=reader_for("https://example.com/post"),
    ).poll_once()

    assert len(pipeline.ingested) == 2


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
        feed_reader=reader_for("https://example.com/post"),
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
