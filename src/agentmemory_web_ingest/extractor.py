"""Extract the main text of an article."""

from __future__ import annotations

from dataclasses import dataclass

import trafilatura


@dataclass(frozen=True)
class Extraction:
    """The parts of an article the pipeline needs."""

    title: str
    canonical_url: str
    text: str


class LowValueArticle(Exception):
    """The page yielded too little text to be worth distilling."""


def extract_article(html: str, url: str, min_text_chars: int = 500) -> Extraction:
    """Extract the title, canonical URL and main text.

    Raises LowValueArticle when trafilatura yields too little text — a page
    that is mostly navigation or a paywall stub has no knowledge value, and
    distilling it would only add noise.
    """
    extracted = trafilatura.extract(
        html,
        url=url,
        include_comments=False,
        include_tables=True,
        favor_precision=True,
    )

    if not extracted:
        raise LowValueArticle(f"{url!r}: no main text found")

    text = extracted.strip()
    if len(text) < min_text_chars:
        raise LowValueArticle(
            f"{url!r}: only {len(text)} characters of text, minimum is {min_text_chars}"
        )

    metadata = trafilatura.extract_metadata(html, default_url=url)
    title = (metadata.title if metadata else None) or ""
    # trafilatura's Document exposes the canonical URL as "url"; it is None
    # when the page declares no canonical link.
    canonical = (metadata.url if metadata else None) or url

    return Extraction(title=title.strip(), canonical_url=canonical, text=text)
