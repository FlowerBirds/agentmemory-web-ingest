"""Run one article from URL to written memories.

The scheduler and the web page both call this, so a change to the ingestion
sequence cannot land in one path and miss the other.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Protocol

from agentmemory_web_ingest.config import Settings
from agentmemory_web_ingest.dedupgate import filter_points
from agentmemory_web_ingest.prefix import content_for, topic_slug


class Pipeline(Protocol):
    """The collaborators the pipeline drives. Faked in tests."""

    def fetch(self, url: str) -> str: ...

    def extract(self, html: str, url: str) -> Any: ...

    def distil(self, text: str) -> Any: ...

    def write(self, content: str, memory_type: str, concepts: list[str]) -> str: ...


@dataclass
class IngestReport:
    """The outcome of ingesting one article."""

    url: str
    title: str = ""
    status: str = "ok"
    summary_written: bool = False
    points_written: int = 0
    points_dropped: int = 0
    memory_ids: list[str] = field(default_factory=list)
    error: str | None = None
    content_hash: str | None = None
    slug: str | None = None


def _concepts(topics: list[str], canonical_url: str, kind: str) -> list[str]:
    """Build the concepts list.

    The source URL goes in the concepts and never in the content: a URL in the
    content is identical text shared by every key point, which pushes the
    within-article Jaccard above the supersession threshold and destroys the
    sibling points.
    """
    return [*topics, f"source:{canonical_url}", f"kind:{kind}"]


def ingest_url(url: str, settings: Settings, pipeline: Pipeline) -> IngestReport:
    """Ingest one article. Never raises; failures are reported."""
    report = IngestReport(url=url)

    try:
        html = pipeline.fetch(url)
        extracted = pipeline.extract(html, url)
        distillation = pipeline.distil(extracted.text)
    except Exception as exc:  # noqa: BLE001 — the report is the contract
        report.status = "failed"
        report.error = str(exc)
        return report

    report.title = extracted.title
    report.content_hash = hashlib.sha256(extracted.text.encode("utf-8")).hexdigest()
    slug = topic_slug(extracted.title)
    report.slug = slug

    points = list(distillation.points)[: settings.max_points]
    kept, dropped = filter_points(points, settings.dedup_threshold)
    report.points_dropped = len(dropped)

    if len(kept) < settings.min_points:
        report.status = "failed"
        report.error = (
            f"only {len(kept)} distinct key points survived deduplication, "
            f"minimum is {settings.min_points}"
        )
        return report

    try:
        summary_id = pipeline.write(
            content_for(slug, "summary", distillation.summary),
            distillation.type,
            _concepts(distillation.topics, extracted.canonical_url, "summary"),
        )
        report.summary_written = True
        report.memory_ids.append(summary_id)

        for index, point in enumerate(kept, start=1):
            memory_id = pipeline.write(
                content_for(slug, f"pt{index}", point),
                distillation.type,
                _concepts(distillation.topics, extracted.canonical_url, "point"),
            )
            report.memory_ids.append(memory_id)
            report.points_written += 1
    except Exception as exc:  # noqa: BLE001 — a partial set is not written back
        report.status = "failed"
        report.error = str(exc)
        return report

    return report


class PipelineImpl:
    """The real pipeline: network, LLM and agentmemory."""

    def __init__(self, settings: Settings):
        self.settings = settings

    def fetch(self, url: str) -> str:
        from agentmemory_web_ingest.fetcher import fetch_html

        return fetch_html(
            url,
            max_bytes=self.settings.max_html_bytes,
            timeout=self.settings.fetch_timeout,
        )

    def extract(self, html: str, url: str) -> Any:
        from agentmemory_web_ingest.extractor import extract_article

        return extract_article(html, url, min_text_chars=self.settings.min_text_chars)

    def distil(self, text: str) -> Any:
        from agentmemory_web_ingest.distiller import distil

        return distil(
            text,
            base_url=self.settings.llm_base_url,
            api_key=self.settings.llm_api_key,
            model=self.settings.llm_model,
            timeout=self.settings.llm_timeout,
        )

    def write(self, content: str, memory_type: str, concepts: list[str]) -> str:
        from agentmemory_web_ingest.writer import write_memory

        result = write_memory(
            base_url=self.settings.agentmemory_url,
            secret=self.settings.agentmemory_secret,
            project=self.settings.agentmemory_project,
            content=content,
            memory_type=memory_type,
            concepts=concepts,
            timeout=self.settings.fetch_timeout,
        )
        return result.memory_id

    def ingest(self, url: str, slug: str | None = None) -> IngestReport:
        """Ingest one article. Manual ingestion records nothing in the store."""
        return ingest_url(url, self.settings, self)
