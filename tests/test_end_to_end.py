"""End-to-end verification against a real agentmemory.

Skipped unless AGENTMEMORY_URL and AGENTMEMORY_SECRET are set, so the suite
still passes without a daemon.

The article is served through respx rather than fetched from the internet, so
the test does not depend on a live page. Everything downstream of the fetch is
real: trafilatura extracts, the LLM distils, the dedup gate filters, and
agentmemory stores and supersedes.
"""

import os

import pytest
import respx

pytestmark = pytest.mark.skipif(
    not (os.environ.get("AGENTMEMORY_URL") and os.environ.get("AGENTMEMORY_SECRET")),
    reason="AGENTMEMORY_URL and AGENTMEMORY_SECRET must be set",
)

ARTICLE_URL = "https://example.com/retrieval-engineering"

ARTICLE_HTML = (
    "<html><head><title>Retrieval Engineering</title></head><body><article>"
    + "<p>" + ("Chunking strategy matters more than chunk size. " * 60) + "</p>"
    + "<p>" + ("The reranker sees the whole query, not just the chunk. " * 60) + "</p>"
    + "<p>" + ("Hybrid search beats either retriever working alone. " * 60) + "</p>"
    + "</article></body></html>"
)


@pytest.fixture
def settings():
    from agentmemory_web_ingest.config import load_settings

    return load_settings()


@respx.mock
def test_key_points_survive_as_separate_latest_memories(settings):
    """The regression the whole design exists to prevent.

    Several key points from one article must all come back with
    isLatest: true. Without the dedup gate, agentmemory's supersession
    destroys the siblings and only the last survives.
    """
    import httpx

    from agentmemory_web_ingest.pipeline import PipelineImpl

    respx.get(ARTICLE_URL).mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=ARTICLE_HTML,
        )
    )

    pipeline = PipelineImpl(settings)
    report = pipeline.ingest(ARTICLE_URL)

    assert report.status == "ok", report.error
    assert report.points_written >= 2

    response = httpx.get(
        f"{settings.agentmemory_url.rstrip('/')}/remember/search",
        params={"query": "chunking strategy reranker hybrid search", "limit": 20},
        headers={"Authorization": f"Bearer {settings.agentmemory_secret}"},
        timeout=30,
    )
    response.raise_for_status()
    body = response.json()
    results = body.get("results", body)

    latest = [item for item in results if item.get("isLatest", True)]
    assert len(latest) >= 2, f"expected the key points to survive, got {results}"
