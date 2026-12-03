import threading

import pytest

from agentmemory_web_ingest.store import Store


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "state.db") as opened:
        yield opened


def test_the_store_can_be_used_from_another_thread(store):
    """The web page serves each request on its own thread.

    `ThreadingHTTPServer` runs a handler per request, so the store's
    connection — opened on the main thread — is touched from a worker thread.
    SQLite refuses that by default, and the page's subscription list is
    exactly the endpoint that breaks.
    """
    store.add_feed("https://example.com/feed.xml", source="web")

    errors = []

    def read_from_a_thread():
        try:
            feeds = store.list_feeds()
            assert len(feeds) == 1
        except Exception as exc:  # noqa: BLE001 — the failure is what is asserted
            errors.append(exc)

    thread = threading.Thread(target=read_from_a_thread)
    thread.start()
    thread.join()

    assert errors == []


def test_concurrent_writes_from_several_threads_all_land(store):
    """Two requests adding a feed at once must not lose either."""
    errors = []

    def add(index):
        try:
            store.add_feed(f"https://example.com/feed{index}.xml", source="web")
        except Exception as exc:  # noqa: BLE001 — the failure is what is asserted
            errors.append(exc)

    threads = [threading.Thread(target=add, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(store.list_feeds()) == 8


def test_feed_can_be_added_and_listed(store):
    store.add_feed("https://example.com/feed.xml", source="web")

    feeds = store.list_feeds()

    assert len(feeds) == 1
    assert feeds[0]["url"] == "https://example.com/feed.xml"
    assert feeds[0]["source"] == "web"
    assert feeds[0]["removed"] == 0


def test_adding_the_same_feed_twice_is_idempotent(store):
    store.add_feed("https://example.com/feed.xml", source="web")
    store.add_feed("https://example.com/feed.xml", source="config")

    feeds = store.list_feeds()
    assert len(feeds) == 1
    assert feeds[0]["source"] == "web"  # the first source wins


def test_removing_a_feed_tombstones_it(store):
    store.add_feed("https://example.com/feed.xml", source="web")

    store.remove_feed("https://example.com/feed.xml")

    assert store.list_feeds() == []
    assert store.is_removed("https://example.com/feed.xml") is True


def test_a_tombstoned_feed_is_not_re_added_by_import(store):
    store.add_feed("https://example.com/feed.xml", source="config")
    store.remove_feed("https://example.com/feed.xml")

    store.import_feeds(["https://example.com/feed.xml"])

    assert store.list_feeds() == []


def test_importing_a_new_feed_marks_its_source(store):
    store.import_feeds(["https://example.com/feed.xml"])

    feeds = store.list_feeds()
    assert feeds[0]["source"] == "config"


def test_import_does_not_overwrite_an_existing_feed(store):
    store.add_feed("https://example.com/feed.xml", source="web")
    store.update_feed("https://example.com/feed.xml", title="My title")

    store.import_feeds(["https://example.com/feed.xml"])

    feeds = store.list_feeds()
    assert feeds[0]["title"] == "My title"
    assert feeds[0]["source"] == "web"


def test_re_adding_a_removed_feed_revives_it_with_its_state(store):
    store.add_feed("https://example.com/feed.xml", source="web")
    store.update_feed(
        "https://example.com/feed.xml",
        etag="abc",
        last_modified="Mon, 01 Jan 2026 00:00:00 GMT",
    )
    store.remove_feed("https://example.com/feed.xml")

    store.add_feed("https://example.com/feed.xml", source="web")

    feeds = store.list_feeds()
    assert len(feeds) == 1
    assert feeds[0]["etag"] == "abc"


def test_feed_poll_interval_can_be_set_and_cleared(store):
    store.add_feed("https://example.com/feed.xml", source="web")

    store.update_feed("https://example.com/feed.xml", poll_interval=60)
    assert store.list_feeds()[0]["poll_interval"] == 60

    store.update_feed("https://example.com/feed.xml", poll_interval=None)
    assert store.list_feeds()[0]["poll_interval"] is None


def test_disabled_feed_is_excluded_from_the_active_list(store):
    store.add_feed("https://example.com/feed.xml", source="web")
    store.update_feed("https://example.com/feed.xml", disabled=True)

    assert store.list_feeds() == []
    assert len(store.list_all_feeds()) == 1


def test_article_round_trips(store):
    store.record_article(
        canonical_url="https://example.com/post",
        feed_url="https://example.com/feed.xml",
        title="A post",
        slug="a-post",
        content_hash="deadbeef",
        status="ok",
        memory_ids=["mem_1", "mem_2"],
    )

    record = store.get_article("https://example.com/post")
    assert record["title"] == "A post"
    assert record["slug"] == "a-post"
    assert record["content_hash"] == "deadbeef"
    assert record["memory_ids"] == ["mem_1", "mem_2"]


def test_article_hash_is_detected_as_unchanged(store):
    store.record_article(
        canonical_url="https://example.com/post",
        feed_url="https://example.com/feed.xml",
        title="A post",
        slug="a-post",
        content_hash="same",
        status="ok",
        memory_ids=[],
    )

    assert store.article_is_unchanged("https://example.com/post", "same") is True
    assert store.article_is_unchanged("https://example.com/post", "different") is False


def test_unknown_article_is_not_unchanged(store):
    assert store.article_is_unchanged("https://example.com/nope", "same") is False


def test_removing_a_feed_keeps_its_articles(store):
    store.add_feed("https://example.com/feed.xml", source="web")
    store.record_article(
        canonical_url="https://example.com/post",
        feed_url="https://example.com/feed.xml",
        title="A post",
        slug="a-post",
        content_hash="hash",
        status="ok",
        memory_ids=["mem_1"],
    )

    store.remove_feed("https://example.com/feed.xml")

    assert store.get_article("https://example.com/post") is not None


def test_article_counts(store):
    store.record_article(
        canonical_url="https://example.com/a",
        feed_url="https://example.com/feed.xml",
        title="A",
        slug="a",
        content_hash="h",
        status="ok",
        memory_ids=[],
    )
    store.record_article(
        canonical_url="https://example.com/b",
        feed_url="https://example.com/feed.xml",
        title="B",
        slug="b",
        content_hash="h",
        status="failed",
        memory_ids=[],
    )

    counts = store.article_counts()
    assert counts["total"] == 2
    assert counts["ok"] == 1
    assert counts["failed"] == 1


def test_feed_failure_count_increments(store):
    store.add_feed("https://example.com/feed.xml", source="web")

    store.record_feed_failure("https://example.com/feed.xml")
    store.record_feed_failure("https://example.com/feed.xml")

    assert store.list_all_feeds()[0]["failures"] == 2


def test_a_successful_poll_resets_the_failure_count(store):
    store.add_feed("https://example.com/feed.xml", source="web")
    store.record_feed_failure("https://example.com/feed.xml")

    store.record_feed_success("https://example.com/feed.xml", etag="e", last_modified="m")

    feed = store.list_all_feeds()[0]
    assert feed["failures"] == 0
    assert feed["etag"] == "e"


def test_the_store_creates_its_parent_directory(tmp_path):
    path = tmp_path / "nested" / "deeper" / "state.db"

    with Store(path):
        pass

    assert path.parent.exists()
