"""Wave A #10: KeywordReranker has no baseline score floor."""
from cortex_indexstore.inmemory import KeywordReranker


def test_zero_overlap_scores_zero():
    """A chunk with no token overlap with the query must score 0.0."""
    r = KeywordReranker()
    scores = r.score(
        query_text="quantum cryptography zircon stack",
        chunks=[("a"*64, "the cat sat on the mat")],
    )
    assert scores[0][1] == 0.0, (
        f"zero-overlap chunk got floored above 0: {scores[0][1]}"
    )


def test_full_overlap_scores_high():
    """Full overlap + phrase presence should approach 1.0."""
    r = KeywordReranker()
    scores = r.score(
        query_text="xsiam natively supports ueba",
        chunks=[("a"*64, "Cortex xsiam natively supports ueba and more")],
    )
    assert scores[0][1] > 0.5


def test_score_range_strict_unit_interval():
    """No score ever exceeds 1.0 or goes below 0.0."""
    r = KeywordReranker()
    scores = r.score(
        query_text="ueba support",
        chunks=[
            ("a"*64, "ueba ueba ueba ueba support support"),
            ("b"*64, "completely unrelated content"),
            ("c"*64, ""),
        ],
    )
    for _, s in scores:
        assert 0.0 <= s <= 1.0, f"out-of-range score: {s}"


def test_empty_query_returns_zero_scores():
    r = KeywordReranker()
    scores = r.score(query_text="", chunks=[("a"*64, "something")])
    assert scores[0][1] == 0.0
