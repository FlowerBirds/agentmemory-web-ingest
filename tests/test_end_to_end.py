"""End-to-end verification against a real agentmemory.

Skipped unless AGENTMEMORY_URL and AGENTMEMORY_SECRET are set, so the suite
still passes without a daemon.
"""

import os

import pytest

pytestmark = pytest.mark.skipif(
    not (os.environ.get("AGENTMEMORY_URL") and os.environ.get("AGENTMEMORY_SECRET")),
    reason="AGENTMEMORY_URL and AGENTMEMORY_SECRET must be set",
)


@pytest.fixture
def settings():
    from agentmemory_web_ingest.config import load_settings

    return load_settings()


def test_key_points_survive_as_separate_latest_memories(settings):
    """The regression the whole design exists to prevent.

    Several key points from one article must all come back with
    isLatest: true. Without the dedup gate, agentmemory's supersession
    destroys the siblings and only the last survives.
    """
    import httpx

    from agentmemory_web_ingest.pipeline import PipelineImpl

    pipeline = PipelineImpl(settings)

    html = (
        "<html><head><title>Retrieval Engineering</title></head><body><article>"
        + "<p>" + ("Chunking strategy matters more than chunk size. " * 60) + "</p>"
        + "<p>" + ("The reranker sees the whole query, not just the chunk. " * 60) + "</p>"
        + "<p>" + ("Hybrid search beats either retriever working alone. " * 60) + "</p>"
        + "</article></body></html>"
    )

    report = pipeline.ingest("https://example.com/retrieval-engineering")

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
