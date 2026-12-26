"""Split an article's main text into memory-sized chunks.

Pure and dependency-free. In chunk mode this replaces the LLM distillation: the
extracted main text is split locally, and each chunk is written as its own
memory. The split has to be deterministic and testable without a network or a
model, because it is now the only thing deciding what a memory contains.

The target size is a memory-sized window (DEFAULT_CHUNK_CHARS). Splitting keeps
each chunk under the limit, prefers paragraph boundaries, falls back to
sentence boundaries for a long paragraph, and hard-splits a single sentence
that still does not fit.
"""

from __future__ import annotations

import re

DEFAULT_CHUNK_CHARS = 1200
# A trailing chunk shorter than this is merged into the previous one: a tail
# fragment is still a memory, and a 30-character memory is worth nothing.
MIN_TAIL_CHARS = 200

# Sentence boundaries in both ASCII and Chinese punctuation. The lookbehind
# keeps the terminator on the preceding sentence.
_SENTENCE_END = re.compile(r"(?<=[.!?。！？;；])[\s]+|(?<=[。！？])")
_PARAGRAPH_BREAK = re.compile(r"\n+")


def _split_long_paragraph(paragraph: str, max_chars: int) -> list[str]:
    """Split one paragraph that exceeds max_chars, on sentence boundaries."""
    pieces: list[str] = []
    current = ""

    for sentence in _SENTENCE_END.split(paragraph):
        sentence = sentence.strip()
        if not sentence:
            continue

        if len(sentence) > max_chars:
            if current:
                pieces.append(current)
                current = ""
            pieces.extend(
                sentence[i : i + max_chars]
                for i in range(0, len(sentence), max_chars)
            )
            continue

        if not current:
            current = sentence
        elif len(current) + 1 + len(sentence) <= max_chars:
            current = f"{current} {sentence}"
        else:
            pieces.append(current)
            current = sentence

    if current:
        pieces.append(current)
    return pieces


def chunk_text(text: str, max_chars: int = DEFAULT_CHUNK_CHARS) -> list[str]:
    """Split the main text into chunks of at most about max_chars characters.

    Paragraphs are the preferred unit: a paragraph that fits is kept whole and
    consecutive paragraphs are packed together up to max_chars. A paragraph
    larger than max_chars is split on sentence boundaries (and hard-split if a
    single sentence is still too long). A short tail chunk is merged into the
    previous one so the article does not end with a fragment.
    """
    if max_chars <= 0:
        raise ValueError(f"max_chars must be > 0, got {max_chars}")

    text = text.strip()
    if not text:
        return []

    pieces: list[str] = []
    for paragraph in _PARAGRAPH_BREAK.split(text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) <= max_chars:
            pieces.append(paragraph)
        else:
            pieces.extend(_split_long_paragraph(paragraph, max_chars))

    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if not current:
            current = piece
        elif len(current) + 1 + len(piece) <= max_chars:
            current = f"{current}\n{piece}"
        else:
            chunks.append(current)
            current = piece
    if current:
        chunks.append(current)

    # A trailing fragment joins the previous chunk when it still fits. The
    # limit is never exceeded: a short last memory is acceptable, an
    # oversized one is not.
    tail_floor = min(MIN_TAIL_CHARS, max_chars)
    if (
        len(chunks) >= 2
        and len(chunks[-1]) < tail_floor
        and len(chunks[-2]) + 1 + len(chunks[-1]) <= max_chars
    ):
        chunks[-2] = f"{chunks[-2]}\n{chunks[-1]}"
        chunks.pop()

    return chunks
