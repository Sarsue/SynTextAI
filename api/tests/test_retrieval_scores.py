"""Known-answer checks for the retrieval scores (MRR, nDCG@10, recall@5)."""
import math

from api.evals.retrieval_check import _ndcg, _scores

CIT = [{"file": "a.pdf", "pages": [3]}]


def row(f, p):
    return {"file_name": f, "page_number": p}


def test_ndcg_is_one_when_the_cited_page_is_first():
    assert _ndcg([row("a.pdf", 3), row("b.pdf", 1)], CIT) == 1.0


def test_ndcg_at_rank_two_and_missing():
    assert math.isclose(_ndcg([row("b.pdf", 1), row("A.PDF", 3)], CIT), 1 / math.log2(3))
    assert _ndcg([row("b.pdf", 1)] * 12 + [row("a.pdf", 3)], CIT) == 0.0  # past rank 10


def test_ndcg_counts_a_page_once():
    two = [{"file": "a.pdf", "pages": [3, 4]}]
    assert _ndcg([row("a.pdf", 3), row("a.pdf", 3)], two) == 1 / (1 + 1 / math.log2(3))


def test_scores():
    s = _scores([{"rank": 1, "ndcg": 1.0}, {"rank": 4, "ndcg": 0.5}, {"rank": None, "ndcg": 0.0}, {"rank": 8, "ndcg": 0.3}])
    assert s["questions"] == 4 and s["recall_at_5"] == 0.5
    assert s["mrr"] == round((1 + 0.25 + 0.125) / 4, 3)
    assert s["ndcg_at_10"] == round(1.8 / 4, 3)
