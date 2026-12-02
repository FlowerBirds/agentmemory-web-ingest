"""The deduplication gate.

Pure and dependency-free. This is the one place where a silent correctness bug
would corrupt the corpus, so it must be unit-testable without a network, an LLM
or agentmemory.

Key points extracted from one article share most of their vocabulary. Left
alone, agentmemory's supersession check destroys the siblings and only the last
one survives, which defeats the point of splitting an article into points. This
gate runs before any write and drops the points that would otherwise supersede
each other.
"""

from __future__ import annotations

from agentmemory_web_ingest.jaccard import jaccard_similarity


def filter_points(points: list[str], threshold: float) -> tuple[list[str], list[str]]:
    """Split points into (kept, dropped).

    A point is dropped when its similarity to an *earlier kept* point exceeds
    the threshold. Comparing against kept points rather than all earlier ones
    means a dropped point cannot cause a later point to be dropped as well.
    """
    kept: list[str] = []
    dropped: list[str] = []

    for point in points:
        if any(jaccard_similarity(point, earlier) > threshold for earlier in kept):
            dropped.append(point)
        else:
            kept.append(point)

    return kept, dropped
