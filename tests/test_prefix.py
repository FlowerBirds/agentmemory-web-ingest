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


def test_content_carries_the_source_url():
    """The URL is in the body, so a reader can find the original."""
    content = content_for(
        "bge-guide", "pt1", "The article says.", "https://example.com/post"
    )

    assert "https://example.com/post" in content


def test_content_without_a_url_has_no_url_marker():
    content = content_for("bge-guide", "pt1", "The article says.")

    assert "http" not in content


def test_the_url_does_not_dominate_the_similarity_score():
    """The URL is one token to agentmemory's tokeniser.

    An earlier design kept the URL out of the content because a URL shared by
    every key point pushed the sibling points' similarity over the
    supersession threshold. That was measured against points of about 150
    characters, where the URL was a third of the text. The points are now
    800-1500 characters, so the URL is a token among fifty and cannot
    dominate. This asserts the assumption still holds.
    """
    from agentmemory_web_ingest.jaccard import jaccard_similarity, jaccard_tokens

    url = "https://www.cnblogs.com/east4ming/p/23849555"
    assert len(jaccard_tokens(url)) == 1

    point = (
        "Use Cache-Aside as the default read/write pattern: on reads, check "
        "Redis first, fall back to MySQL on a miss, then populate the cache; "
        "on writes, update MySQL and delete the key after commit. The delete "
        "must not run inside the transaction, because the transaction has not "
        "committed yet and a concurrent reader can repopulate the stale value "
        "before the commit lands, which is the most common cache-aside bug."
    )
    other = (
        "Implement delayed double delete for the write path: delete the Redis "
        "key, commit the MySQL transaction, then delete again after a short "
        "delay. The second delete catches the value a racing reader wrote "
        "back, so the sleep is not optional and has to exceed the cache round "
        "trip rather than being a round number."
    )

    without = jaccard_similarity(point, other)
    with_url = jaccard_similarity(
        f"{point} 原文: {url}", f"{other} 原文: {url}"
    )

    assert with_url < 0.7
    assert with_url - without < 0.1


def test_role_index_is_part_of_the_token():
    assert "pt2" in build_prefix("slug", "pt2")
