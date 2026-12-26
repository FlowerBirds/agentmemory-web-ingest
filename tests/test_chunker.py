import pytest

from agentmemory_web_ingest.chunker import chunk_text


def test_empty_text_yields_no_chunks():
    assert chunk_text("") == []
    assert chunk_text("   \n  ") == []


def test_a_short_text_is_one_chunk():
    assert chunk_text("A short article about indexes.", max_chars=1200) == [
        "A short article about indexes."
    ]


def test_paragraphs_are_packed_together_up_to_the_limit():
    text = "para one\n\npara two\n\npara three"

    chunks = chunk_text(text, max_chars=20)

    assert chunks == ["para one\npara two", "para three"]


def test_no_chunk_exceeds_the_limit_when_paragraphs_fit():
    paragraphs = [f"paragraph {i} " + "x" * 50 for i in range(10)]
    text = "\n\n".join(paragraphs)

    chunks = chunk_text(text, max_chars=120)

    assert len(chunks) > 1
    assert all(len(chunk) <= 120 for chunk in chunks)
    assert [p for chunk in chunks for p in chunk.split("\n")] == paragraphs


def test_a_long_paragraph_is_split_on_sentence_boundaries():
    paragraph = ". ".join(f"sentence number {i} is here" for i in range(10)) + "."

    chunks = chunk_text(paragraph, max_chars=60)

    assert len(chunks) > 1
    assert all(len(chunk) <= 60 for chunk in chunks)
    assert "".join(chunks).replace(" ", "") == paragraph.replace(" ", "")


def test_a_chinese_paragraph_is_split_on_chinese_punctuation():
    paragraph = "".join(f"第{i}句讲的是检索增强生成的方法。" for i in range(10))

    chunks = chunk_text(paragraph, max_chars=40)

    assert len(chunks) > 1
    assert all(len(chunk) <= 40 for chunk in chunks)
    for chunk in chunks:
        assert chunk.endswith("。")


def test_a_single_sentence_longer_than_the_limit_is_hard_split():
    text = "x" * 250

    chunks = chunk_text(text, max_chars=100)

    assert len(chunks) == 3
    assert all(len(chunk) <= 100 for chunk in chunks)
    assert "".join(chunks) == text


def test_a_tiny_tail_fragment_joins_the_previous_chunk_when_it_fits():
    text = "a" * 150 + "\n\n" + "b" * 30

    chunks = chunk_text(text, max_chars=200)

    assert chunks == ["a" * 150 + "\n" + "b" * 30]


def test_a_tiny_tail_that_does_not_fit_stays_its_own_chunk():
    text = "a" * 190 + "\n\n" + "b" * 30

    chunks = chunk_text(text, max_chars=200)

    assert chunks == ["a" * 190, "b" * 30]


def test_a_non_positive_limit_is_rejected():
    with pytest.raises(ValueError):
        chunk_text("anything", max_chars=0)
