"""The memory prefix.

The prefix lets a re-crawl find and supersede the article's own previous
memories, and separates sibling key points on ASCII bodies.

    [web <topic-slug> summary] <summary text>
    [web <topic-slug> pt<n>]   <point text>

Three whitespace-separated ASCII tokens, each longer than two characters so
they survive agentmemory's tokeniser's length filter. The slug is shared by
every memory of one article — that is what makes a re-crawl supersede — while
the role marker differs per memory.

On CJK bodies the prefix cannot separate siblings: agentmemory tokenises CJK as
character bigrams, so an ASCII prefix barely moves the Jaccard score. The
dedup gate is what guarantees separation there. The prefix does what it can.
"""

from __future__ import annotations

import re

_SLUG_MAX_LENGTH = 32
_SLUG_FALLBACK = "article"

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def topic_slug(title: str) -> str:
    """Derive a short ASCII slug from an article title.

    Lowercased, non-alphanumerics collapsed to a single dash, truncated to 32
    characters. The slug must be stable across re-crawls of the same article,
    so it is stored in the local store on first ingest and reused thereafter.

    A title with no ASCII alphanumerics — a Chinese title, for instance —
    produces the fallback. It is a valid token, and the slug's job is to be
    shared across an article's memories rather than to be distinctive.
    """
    slug = _NON_ALNUM.sub("-", title.lower()).strip("-")
    if not slug:
        return _SLUG_FALLBACK
    return slug[:_SLUG_MAX_LENGTH].strip("-") or _SLUG_FALLBACK


def build_prefix(slug: str, role: str) -> str:
    """Build the bracketed prefix for one memory."""
    return f"[web {slug} {role}]"


def content_for(slug: str, role: str, text: str) -> str:
    """Build the full memory content: the prefix followed by the text."""
    return f"{build_prefix(slug, role)} {text}"
