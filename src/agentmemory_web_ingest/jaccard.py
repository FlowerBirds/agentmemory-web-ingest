"""A faithful port of agentmemory's jaccardSimilarity.

The original is `jaccardSimilarity` in agentmemory's `src/state/schema.ts`
(lines 91-143). This module reproduces its behaviour so that the deduplication
gate's threshold means the same thing on both sides.

Two details of the original are load-bearing:

- CJK text is tokenised into character bigrams. The original additionally adds
  jieba word segments when the optional `@node-rs/jieba` dependency is
  installed, but its own comment records that the bigrams exist precisely so
  that near-identical strings still overlap "even when the optional segmenter
  deps fall back to whole-string tokenization". Bigrams are the stable subset,
  and whether an optional npm dependency is installed is not something this
  service can observe or control.
- An empty token set falls back to exact normalised equality rather than to 1.
  Short ASCII strings such as "AI" tokenise to nothing, so "AI" and "ML" must
  score 0 — returning 1 would let unrelated short memories falsely supersede
  each other.
"""

from __future__ import annotations

import unicodedata

# Han, Hiragana, Katakana, Hangul — the same scripts the original matches.
_CJK_RANGES = (
    (0x4E00, 0x9FFF),  # CJK Unified Ideographs
    (0x3400, 0x4DBF),  # Extension A
    (0x20000, 0x2A6DF),  # Extension B
    (0xF900, 0xFAFF),  # Compatibility Ideographs
    (0x3040, 0x309F),  # Hiragana
    (0x30A0, 0x30FF),  # Katakana
    (0x31F0, 0x31FF),  # Katakana phonetic extensions
    (0xAC00, 0xD7AF),  # Hangul syllables
    (0x1100, 0x11FF),  # Hangul jamo
)


def _is_cjk_char(char: str) -> bool:
    code = ord(char)
    return any(low <= code <= high for low, high in _CJK_RANGES)


def has_cjk(text: str) -> bool:
    """True if the text contains any CJK character."""
    return any(_is_cjk_char(char) for char in text)


def jaccard_tokens(text: str) -> set[str]:
    """Tokenise text the way agentmemory's jaccardSimilarity does."""
    if not has_cjk(text):
        return {token for token in text.split() if len(token) > 2}

    tokens: set[str] = set()
    for raw in text.split():
        if not raw:
            continue
        if has_cjk(raw):
            chars = list(raw)
            if len(chars) == 1:
                tokens.add(chars[0])
            else:
                for index in range(len(chars) - 1):
                    tokens.add(chars[index] + chars[index + 1])
        elif len(raw) > 2:
            tokens.add(raw)
    return tokens


def _normalise_equal(a: str, b: str) -> bool:
    return " ".join(a.split()) == " ".join(b.split())


def jaccard_similarity(a: str, b: str) -> float:
    """Return the Jaccard similarity of two strings, as agentmemory computes it."""
    na = unicodedata.normalize("NFC", a)
    nb = unicodedata.normalize("NFC", b)

    set_a = jaccard_tokens(na)
    set_b = jaccard_tokens(nb)

    if not set_a or not set_b:
        # An empty token set carries no overlap signal. Fall back to exact
        # normalised equality so the identical short memory still supersedes,
        # while unrelated short strings correctly score 0.
        return 1.0 if _normalise_equal(na, nb) else 0.0

    intersection = len(set_a & set_b)
    return intersection / (len(set_a) + len(set_b) - intersection)
