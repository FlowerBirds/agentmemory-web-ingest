import pytest

from agentmemory_web_ingest.pipeline import IngestReport, ingest_url


class FakePipeline:
    """Stands in for the network, the LLM and agentmemory."""

    def __init__(self, points=None, summary="A summary."):
        self.points = (
            points
            if points is not None
            else [
                "First distinct point about the topic.",
                "Second distinct point with different words entirely.",
            ]
        )
        self.summary = summary
        self.fetched = []
        self.written = []

    def fetch(self, url):
        self.fetched.append(url)
        return f"<html><body><p>{'text ' * 200}</p></body></html>"

    def extract(self, html, url):
        class Extracted:
            title = "The Title"
            canonical_url = url
            text = "text " * 200

        return Extracted()

    def distil(self, text):
        class Distilled:
            pass

        distilled = Distilled()
        distilled.summary = self.summary
        distilled.points = list(self.points)
        distilled.topics = ["topic"]
        distilled.type = "fact"
        return distilled

    def write(self, content, memory_type, concepts):
        self.written.append((content, memory_type, concepts))
        return f"mem_{len(self.written)}"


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
        min_text_chars=10,
        dedup_threshold=0.7,
        min_points=1,
        max_points=8,
    )


def test_writes_a_summary_and_the_points(settings):
    fake = FakePipeline()

    report = ingest_url("https://example.com/post", settings, fake)

    assert isinstance(report, IngestReport)
    assert report.status == "ok"
    assert report.summary_written is True
    assert report.points_written == 2
    assert report.points_dropped == 0
    assert len(report.memory_ids) == 3


def test_the_summary_is_written_first(settings):
    fake = FakePipeline()

    ingest_url("https://example.com/post", settings, fake)

    assert fake.written[0][0].startswith("[web ")
    assert " summary]" in fake.written[0][0]
    assert " pt1]" in fake.written[1][0]


def test_the_source_url_is_in_the_concepts_not_the_content(settings):
    fake = FakePipeline()

    ingest_url("https://example.com/post", settings, fake)

    content, _type, concepts = fake.written[1]
    assert "https://example.com/post" not in content
    assert "source:https://example.com/post" in concepts
    assert "kind:point" in concepts


def test_the_summary_concept_is_marked_as_a_summary(settings):
    fake = FakePipeline()

    ingest_url("https://example.com/post", settings, fake)

    _content, _type, concepts = fake.written[0]
    assert "kind:summary" in concepts


def test_duplicate_points_are_dropped_and_reported(settings):
    fake = FakePipeline(points=["the same thing", "the same thing"])

    report = ingest_url("https://example.com/post", settings, fake)

    assert report.points_written == 1
    assert report.points_dropped == 1


def test_an_article_whose_points_all_collapse_to_one_is_still_written(settings):
    """One surviving point is enough — the design skips only when none survive.

    The gate drops the near-duplicates; what remains is the article's one
    distinct idea. Skipping the article would throw away a real point.
    """
    fake = FakePipeline(points=["the same thing"] * 4)

    report = ingest_url("https://example.com/post", settings, fake)

    assert report.status == "ok"
    assert report.points_written == 1
    assert report.points_dropped == 3


def test_an_article_with_no_points_at_all_fails(settings):
    """A distillation with no points cannot be written; the article is skipped."""
    fake = FakePipeline(points=[])

    report = ingest_url("https://example.com/post", settings, fake)

    assert report.status == "failed"
    assert report.memory_ids == []


def test_too_few_points_after_dedup_fails(settings):
    from dataclasses import replace

    fake = FakePipeline(points=["the same thing", "the same thing"])

    # min_points = 2: one surviving point is not enough.
    report = ingest_url(
        "https://example.com/post", replace(settings, min_points=2), fake
    )

    assert report.status == "failed"
    assert report.error


def test_a_fetch_failure_is_reported(settings):
    class Failing(FakePipeline):
        def fetch(self, url):
            from agentmemory_web_ingest.fetcher import PermanentFetchError

            raise PermanentFetchError("404")

    report = ingest_url("https://example.com/gone", settings, Failing())

    assert report.status == "failed"
    assert "404" in report.error


def test_the_report_carries_the_title(settings):
    fake = FakePipeline()

    report = ingest_url("https://example.com/post", settings, fake)

    assert report.title == "The Title"


def test_memory_ids_are_recorded(settings):
    fake = FakePipeline()

    report = ingest_url("https://example.com/post", settings, fake)

    assert report.memory_ids == ["mem_1", "mem_2", "mem_3"]


def test_the_content_hash_is_of_the_extracted_text(settings):
    import hashlib

    fake = FakePipeline()

    report = ingest_url("https://example.com/post", settings, fake)

    expected = hashlib.sha256(("text " * 200).encode("utf-8")).hexdigest()
    assert report.content_hash == expected


def test_the_points_are_capped_at_max_points(settings):
    from dataclasses import replace

    # Points that share no vocabulary, so the gate keeps all of them.
    points = [
        "alpha retrieval embedding vector index shard bucket",
        "beta generation decoding sampling token beam beam search",
        "gamma parsing tokenization unicode normalization encoding",
        "delta caching eviction ttl expiry retention garbage",
        "epsilon scaling throughput latency profiling tracing",
        "zeta schema migration versioning backward compatibility",
        "eta testing mocking fixtures stubs doubles fakes",
        "theta deployment rollout rollback canary progressive",
        "iota monitoring metrics logging tracing observability",
        "kappa concurrency locking transactions isolation atomic",
    ]
    fake = FakePipeline(points=points)

    report = ingest_url("https://example.com/post", replace(settings, max_points=3), fake)

    assert report.points_written == 3


def test_a_write_failure_is_reported_and_the_status_is_failed(settings):
    class FailingWriter(FakePipeline):
        def write(self, content, memory_type, concepts):
            raise RuntimeError("agentmemory is down")

    report = ingest_url("https://example.com/post", settings, FailingWriter())

    assert report.status == "failed"
    assert "agentmemory is down" in report.error


def test_a_failure_never_raises(settings):
    class Exploding(FakePipeline):
        def fetch(self, url):
            raise ValueError("boom")

    report = ingest_url("https://example.com/post", settings, Exploding())

    assert report.status == "failed"
    assert report.error == "boom"
