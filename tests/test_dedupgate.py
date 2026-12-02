from agentmemory_web_ingest.dedupgate import filter_points


def test_identical_points_collapse_to_one():
    points = ["the same thing", "the same thing", "another thing"]

    kept, dropped = filter_points(points, threshold=0.7)

    assert kept == ["the same thing", "another thing"]
    assert dropped == ["the same thing"]


def test_genuinely_different_points_both_survive():
    points = [
        "always use express-jwt middleware for token validation",
        "the quick brown fox jumps over the lazy dog",
    ]

    kept, dropped = filter_points(points, threshold=0.7)

    assert kept == points
    assert dropped == []


def test_similar_points_are_dropped():
    points = [
        "always use express-jwt middleware for token validation",
        "always use express-jwt middleware for request validation",
    ]

    kept, dropped = filter_points(points, threshold=0.7)

    assert kept == [points[0]]
    assert dropped == [points[1]]


def test_threshold_boundary_is_respected_exactly():
    """0.75 similarity against a 0.75 threshold: kept (the check is 'exceeds')."""
    a = "always use express-jwt middleware for token validation"
    b = "always use express-jwt middleware for request validation"

    kept, _dropped = filter_points([a, b], threshold=0.75)
    assert kept == [a, b]

    kept, dropped = filter_points([a, b], threshold=0.7)
    assert kept == [a]
    assert dropped == [b]


def test_cjk_siblings_are_separated():
    points = [
        "[web alpha pt1] 查询侧需要添加指令前缀，文档侧不加。",
        "[web beta pt2] 查询侧需要添加指令前缀，文档侧不加。",
    ]

    kept, dropped = filter_points(points, threshold=0.7)

    assert kept == [points[0]]
    assert dropped == [points[1]]


def test_empty_input_returns_empty():
    assert filter_points([], threshold=0.7) == ([], [])


def test_single_point_is_kept():
    assert filter_points(["only one"], threshold=0.7) == (["only one"], [])


def test_a_dropped_point_does_not_cause_a_later_point_to_drop():
    """A point is compared against the kept points, not against every earlier one.

    The third point is similar to the second, which was itself dropped. It must
    still be kept, because the second one is not going to be written.
    """
    a = "always use express-jwt middleware for token validation"
    b = "always use express-jwt middleware for request validation"
    c = "the quick brown fox jumps over the lazy dog"

    kept, dropped = filter_points([a, b, c], threshold=0.7)

    assert kept == [a, c]
    assert dropped == [b]
