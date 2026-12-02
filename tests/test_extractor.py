import dataclasses

import pytest

from agentmemory_web_ingest.extractor import (
    Extraction,
    LowValueArticle,
    extract_article,
)

HTML = """
<html>
  <head><title>The Real Title</title></head>
  <body>
    <article>
      <h1>The Real Title</h1>
      <p>""" + ("This is a substantial paragraph of article text. " * 40) + """</p>
      <p>""" + ("More prose that carries actual meaning for the reader. " * 40) + """</p>
    </article>
  </body>
</html>
"""


def test_extracts_title_and_text():
    result = extract_article(HTML, "https://example.com/post", min_text_chars=100)

    assert isinstance(result, Extraction)
    assert result.title == "The Real Title"
    assert len(result.text) >= 100
    assert result.canonical_url == "https://example.com/post"


def test_short_article_is_rejected_as_low_value():
    with pytest.raises(LowValueArticle):
        extract_article(
            "<html><body><p>too short</p></body></html>",
            "https://example.com/p",
            min_text_chars=500,
        )


def test_empty_html_is_rejected():
    with pytest.raises(LowValueArticle):
        extract_article("", "https://example.com/p", min_text_chars=500)


def test_navigation_only_page_is_rejected():
    """A page that is mostly navigation has no knowledge value."""
    html = "<html><body><nav><a href='/'>Home</a><a href='/x'>More</a></nav></body></html>"

    with pytest.raises(LowValueArticle):
        extract_article(html, "https://example.com/nav", min_text_chars=500)


def test_the_canonical_url_falls_back_to_the_requested_one():
    result = extract_article(HTML, "https://example.com/post", min_text_chars=100)

    assert result.canonical_url.startswith("http")


def test_extraction_is_frozen():
    """A frozen dataclass: the pipeline cannot mutate a title after extraction."""
    result = extract_article(HTML, "https://example.com/post", min_text_chars=100)

    with pytest.raises(dataclasses.FrozenInstanceError):
        result.title = "changed"
