from agentmemory_web_ingest.prefix import (
    build_prefix,
    content_for,
    topic_slug,
)


def test_slug_is_lowercase_ascii_with_dashes():
    assert topic_slug("BGE Retrieval Guide") == "bge-retrieval-guide"


def test_slug_collapses_non_alphanumerics():
    assert topic_slug("What's New in Python 3.12?!") == "what-s-new-in-python-3-12"


def test_slug_is_truncated_to_32_characters():
    slug = topic_slug("a" * 100)
    assert len(slug) == 32


def test_slug_of_empty_title_falls_back():
    assert topic_slug("") == "article"
    assert topic_slug("!!!") == "article"


def test_slug_of_cjk_title_is_stable():
    """A CJK title yields an empty slug, which must still be a valid token."""
    slug = topic_slug("检索工程指南")

    assert slug == "article"
    assert len(slug) > 2  # survives agentmemory's tokeniser length filter


def test_summary_and_point_prefixes_differ():
    assert build_prefix("bge-guide", "summary") == "[web bge-guide summary]"
    assert build_prefix("bge-guide", "pt1") == "[web bge-guide pt1]"


def test_every_prefix_token_survives_the_tokeniser():
    """agentmemory drops ASCII tokens of two characters or fewer.

    The brackets attach to the neighbouring words, so the tokens are '[web',
    'bge-guide' and 'summary]'. What matters is that each one is long enough
    to survive the filter — otherwise the prefix would contribute nothing to
    the similarity score and the re-crawl could not find its own predecessor.
    """
    from agentmemory_web_ingest.jaccard import jaccard_tokens

    prefix = build_prefix("bge-guide", "summary")
    tokens = jaccard_tokens(prefix)

    assert len(tokens) == 3
    assert all(len(token) > 2 for token in tokens)
    assert "bge-guide" in tokens


def test_content_joins_prefix_and_text():
    assert (
        content_for("bge-guide", "summary", "The article says.")
        == "[web bge-guide summary] The article says."
    )


def test_role_index_is_part_of_the_token():
    assert "pt2" in build_prefix("slug", "pt2")
