"""Run one article from URL to written memories.

The scheduler and the web page both call this, so a change to the ingestion
sequence cannot land in one path and miss the other.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from agentmemory_web_ingest.chunker import chunk_text
from agentmemory_web_ingest.config import Settings
from agentmemory_web_ingest.dedupgate import filter_points
from agentmemory_web_ingest.prefix import content_for, topic_slug

logger = logging.getLogger(__name__)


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


def _concept_key(name: str) -> str:
    """A comparison key for a concept name.

    The stack and the topics describe the same technology in different
    casing and punctuation: "spring-boot" against "Spring Boot". Compared
    literally they look like two different things, and the concept list ends
    up carrying both. The key folds the case and the separators so the two
    are recognised as one name.
    """
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def _concepts(
    topics: list[str], concepts: list[str], canonical_url: str, kind: str
) -> list[str]:
    """Build the concepts list.

    The concepts carry the article's technology stack — the languages,
    frameworks and tools it involves — plus its topics, so that an engineer
    searching for "spring-boot" or "mysql" finds the article.

    The stack and the topics overlap often: a topic is "Spring Boot" and the
    stack is "spring-boot". Both are kept, but a name that appears in both is
    written once, so the list stays a set of names rather than a tally.

    The source URL goes in the concepts as `source:<url>`. It also goes in the
    content, where a reader can see it; see `prefix.content_for` for why that
    no longer risks the sibling points superseding each other.
    """
    merged: list[str] = []
    seen: set[str] = set()
    for name in [*concepts, *topics]:
        key = _concept_key(name)
        if key in seen:
            continue
        seen.add(key)
        merged.append(name)
    return [*merged, f"source:{canonical_url}", f"kind:{kind}"]


def _write_chunks(
    url: str,
    extracted: Any,
    slug: str,
    settings: Settings,
    pipeline: Pipeline,
    report: IngestReport,
) -> IngestReport:
    """Write the extracted main text as chunks, without calling the LLM.

    Each chunk is a memory of the same shape the LLM path produces —
    `[web <slug> pt<n>] <text> 原文: <url>` — carrying `source:<url>` and
    `kind:point` in its concepts. The dedup gate still runs, so two chunks
    that would supersede each other inside agentmemory are not both written.

    The article's full text is the point of this path, so the chunk count is
    not capped at max_points and the min_points floor does not apply: an
    article that yields one chunk is still written, and only an article whose
    every chunk collapses is failed.
    """
    chunks = chunk_text(extracted.text, max_chars=settings.chunk_chars)
    kept, dropped = filter_points(chunks, settings.dedup_threshold)
    report.points_dropped = len(dropped)

    logger.info(
        "chunked: url=%s title=%r chunks=%d kept=%d dropped=%d",
        url,
        extracted.title,
        len(chunks),
        len(kept),
        len(dropped),
    )

    if not kept:
        report.status = "failed"
        report.error = "no distinct chunks survived deduplication"
        logger.error("the article was skipped: url=%s kept=0", url)
        return report

    try:
        for index, chunk in enumerate(kept, start=1):
            memory_id = pipeline.write(
                content_for(slug, f"pt{index}", chunk, extracted.canonical_url),
                "fact",
                _concepts([], [], extracted.canonical_url, "point"),
            )
            report.memory_ids.append(memory_id)
            report.points_written += 1
    except Exception as exc:  # noqa: BLE001 — a partial set is not written back
        report.status = "failed"
        report.error = str(exc)
        logger.error(
            "the write failed: url=%s written=%d error=%s",
            url,
            len(report.memory_ids),
            exc,
        )
        return report

    logger.info(
        "written: url=%s memories=%d chunks=%d",
        url,
        len(report.memory_ids),
        report.points_written,
    )
    return report


def ingest_url(url: str, settings: Settings, pipeline: Pipeline) -> IngestReport:
    """Ingest one article. Never raises; failures are reported."""
    report = IngestReport(url=url)

    try:
        html = pipeline.fetch(url)
        extracted = pipeline.extract(html, url)
    except Exception as exc:  # noqa: BLE001 — the report is the contract
        report.status = "failed"
        report.error = str(exc)
        logger.error("the ingestion failed at the read stage: url=%s error=%s", url, exc)
        return report

    report.title = extracted.title
    report.content_hash = hashlib.sha256(extracted.text.encode("utf-8")).hexdigest()
    slug = topic_slug(extracted.title)
    report.slug = slug

    if settings.distill_mode == "chunk":
        return _write_chunks(url, extracted, slug, settings, pipeline, report)

    try:
        distillation = pipeline.distil(extracted.text)
    except Exception as exc:  # noqa: BLE001 — the report is the contract
        report.status = "failed"
        report.error = str(exc)
        logger.error("the ingestion failed at the distil stage: url=%s error=%s", url, exc)
        return report

    # The article was read and understood, and it is not about software. The
    # corpus exists to serve a coding agent, so an entry about the author's
    # holiday is noise. This is a skip, not a failure: nothing went wrong.
    if not distillation.relevant:
        report.status = "skipped"
        report.error = "the article is not about software development"
        logger.info(
            "skipped as irrelevant: url=%s title=%r", url, extracted.title
        )
        return report

    points = list(distillation.points)[: settings.max_points]
    kept, dropped = filter_points(points, settings.dedup_threshold)
    report.points_dropped = len(dropped)

    logger.info(
        "distilled: url=%s title=%r type=%s points=%d kept=%d dropped=%d "
        "concepts=%s",
        url,
        extracted.title,
        distillation.type,
        len(points),
        len(kept),
        len(dropped),
        ",".join(distillation.concepts) or "-",
    )

    if len(kept) < settings.min_points:
        report.status = "failed"
        report.error = (
            f"only {len(kept)} distinct key points survived deduplication, "
            f"minimum is {settings.min_points}"
        )
        logger.error(
            "the article was skipped: url=%s kept=%d minimum=%s",
            url,
            len(kept),
            settings.min_points,
        )
        return report

    try:
        summary_id = pipeline.write(
            content_for(
                slug, "summary", distillation.summary, extracted.canonical_url
            ),
            distillation.type,
            _concepts(
                distillation.topics,
                distillation.concepts,
                extracted.canonical_url,
                "summary",
            ),
        )
        report.summary_written = True
        report.memory_ids.append(summary_id)

        for index, point in enumerate(kept, start=1):
            memory_id = pipeline.write(
                content_for(slug, f"pt{index}", point, extracted.canonical_url),
                distillation.type,
                _concepts(
                    distillation.topics,
                    distillation.concepts,
                    extracted.canonical_url,
                    "point",
                ),
            )
            report.memory_ids.append(memory_id)
            report.points_written += 1
    except Exception as exc:  # noqa: BLE001 — a partial set is not written back
        report.status = "failed"
        report.error = str(exc)
        logger.error(
            "the write failed: url=%s written=%d error=%s",
            url,
            len(report.memory_ids),
            exc,
        )
        return report

    logger.info(
        "written: url=%s memories=%d points=%d",
        url,
        len(report.memory_ids),
        report.points_written,
    )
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
            reasoning_split=self.settings.llm_reasoning_split,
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
