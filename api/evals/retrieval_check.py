"""Did search bring back the page the answer needs? Retrieval, scored on its own.

    docker exec -w /app syntextaiapp-local python -m api.evals.retrieval_check \
        --spec api/evals/hvac_benchmark.yaml --workspace 7354
    docker exec -w /app syntextaiapp-local python -m api.evals.retrieval_check \
        --spec api/evals/citation_benchmark.yaml --workspace 4219

WHY THIS EXISTS

The benchmarks score the final answer, so a page search never found and a page
the writer misread fail the same way, and one hides the other. On 2026-10-16 a
re-chunk moved Carrier p62 from the top 5 to 6th and 8th for two questions;
the answer benchmark showed it only as "Q9 and Q10 fail", an hour later, with
model noise of about 3 questions per pass on top. Azure's RAG guide says to
evaluate each step independently; this is that step.

WHAT IT MEASURES

For every question that cites pages, the question text goes through
api/query/retrieval.retrieve exactly as the coordinator's search tool calls it, against the
benchmark workspace. A question is found at k when every source it requires
has one of its pages in the top k (with any_citation, any one source will do).
k = 5 is what one search hands the coordinator (tools.SEARCH_TOP_K); 25 says
whether the page is reachable at all.

The question text stands in for the queries the coordinator writes, which vary
run to run. That makes this deterministic: no model runs, the same code and
data give the same number, and a change of one question is real. It is a
proxy, not the answer path; it can disagree with the benchmark, and when it
does the disagreement is worth reading.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import math
import os
from pathlib import Path
from statistics import median

import yaml

from api.agents.tools import SEARCH_TOP_K
from api.repositories.repository_manager import RepositoryManager
from api.query.retrieval import retrieve

DEPTH = 25
RESULTS = Path(__file__).resolve().parent / "results"


NDCG_K = 10


def _ndcg(rows, citations, k: int = NDCG_K) -> float:
    """Binary relevance: a result counts when its file and page are cited.

    The ideal ranking puts every cited page first, up to k of them.
    """
    wanted = {(c["file"].lower(), p) for c in citations for p in c["pages"]}
    seen, dcg = set(), 0.0
    for i, r in enumerate(rows[:k], 1):
        key = ((r.get("file_name") or "").lower(), r.get("page_number"))
        if key in wanted and key not in seen:
            seen.add(key)
            dcg += 1 / math.log2(i + 1)
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(len(wanted), k) + 1))
    return dcg / ideal if ideal else 0.0


def _scores(items: list[dict]) -> dict:
    """Recall@5, MRR and nDCG@10 over a group of questions."""
    n = len(items)
    if not n:
        return {"questions": 0}
    return {
        "questions": n,
        f"recall_at_{SEARCH_TOP_K}": round(
            sum(1 for p in items if p["rank"] is not None and p["rank"] <= SEARCH_TOP_K) / n, 3),
        "mrr": round(sum(1 / p["rank"] for p in items if p["rank"]) / n, 3),
        f"ndcg_at_{NDCG_K}": round(sum(p["ndcg"] for p in items) / n, 3),
    }


def _rank_of(rows, file_name: str, pages) -> int | None:
    for i, r in enumerate(rows, 1):
        if (r.get("file_name") or "").lower() == file_name.lower() and r.get("page_number") in pages:
            return i
    return None


async def check(spec: Path, workspace_id: int) -> dict:
    store = RepositoryManager()
    questions = [q for q in yaml.safe_load(spec.read_text())["questions"] if q.get("citations")]
    per_question = []
    for q in questions:
        # The same step every search in the product takes (embed, search,
        # rerank when RERANK_URL is set), so a reranker shows up here.
        rows = await retrieve(
            store, query=q["question"], user_id=0, workspace_id=workspace_id, top_k=DEPTH,
        )
        ranks = [_rank_of(rows, c["file"], set(c["pages"])) for c in q["citations"]]
        known = [r for r in ranks if r is not None]
        if q.get("any_citation"):
            worst = min(known) if known else None
        else:
            worst = max(ranks) if None not in ranks else None
        per_question.append({
            "id": q["id"], "category": q.get("category"), "ranks": ranks, "rank": worst,
            "ndcg": round(_ndcg(rows, q["citations"]), 3),
        })

    def found(k):
        return sum(1 for p in per_question if p["rank"] is not None and p["rank"] <= k)

    ranked = [p["rank"] for p in per_question if p["rank"] is not None]
    return {
        "kind": "retrieval",
        "spec": spec.name,
        "workspace": workspace_id,
        "reranker": os.getenv("RERANK_URL", "").rsplit("/", 1)[-1] or None,
        "questions": len(per_question),
        f"found_at_{SEARCH_TOP_K}": found(SEARCH_TOP_K),
        f"found_at_{DEPTH}": found(DEPTH),
        "median_rank": median(ranked) if ranked else None,
        "scores": _scores(per_question),
        "by_category": {
            c: _scores([p for p in per_question if p["category"] == c])
            for c in sorted({p["category"] for p in per_question if p["category"]})
        },
        "missed": [p["id"] for p in per_question if p["rank"] is None or p["rank"] > SEARCH_TOP_K],
        "per_question": per_question,
        "finished_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", type=Path, required=True)
    ap.add_argument("--workspace", type=int, required=True)
    args = ap.parse_args()
    out = asyncio.run(check(args.spec, args.workspace))
    RESULTS.mkdir(exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    path = RESULTS / f"{stamp}-retrieval-{args.spec.stem}.json"
    path.write_text(json.dumps(out, indent=2))
    from api.evals.release_gate import prune_results
    prune_results()
    print(f"{out['spec']}: found at {SEARCH_TOP_K} {out[f'found_at_{SEARCH_TOP_K}']}/{out['questions']}, "
          f"at {DEPTH} {out[f'found_at_{DEPTH}']}/{out['questions']}, median rank {out['median_rank']}, "
          f"missed at {SEARCH_TOP_K}: {out['missed']}")
    sc = out["scores"]
    print(f"recall@{SEARCH_TOP_K} {sc[f'recall_at_{SEARCH_TOP_K}']}  MRR {sc['mrr']}  nDCG@{NDCG_K} {sc[f'ndcg_at_{NDCG_K}']}")
    for c, v in out["by_category"].items():
        print(f"  {c:28} n={v['questions']:3}  recall@{SEARCH_TOP_K} {v[f'recall_at_{SEARCH_TOP_K}']}  "
              f"MRR {v['mrr']}  nDCG@{NDCG_K} {v[f'ndcg_at_{NDCG_K}']}")
    print(f"written to {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
