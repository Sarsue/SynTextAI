"""Our pipeline on ViDoRe V3, the public benchmark for questions over real PDFs.

    python -m api.evals.vidore fetch     --set hr --data <dir>
    python -m api.evals.vidore retrieval --set hr --data <dir> --workspace <id> [--quick [--rerank]]
    python -m api.evals.vidore answers   --set hr --data <dir> --workspace <id> \
        --base-url http://... --token <session> [--limit 100]

WHY THIS ONE

Our own question sets are small and we wrote them. ViDoRe V3 (arXiv 2601.08620,
CC BY 4.0) is someone else's: real reports full of tables and charts, questions
by people who had not just read the page, the right pages marked by human
annotators, and every question in six languages over English or French
documents. The paper gives scores for other systems on the same pages.

HOW IT IS RUN

`fetch` saves the questions, the judgements, the page list and the original
PDFs. Upload the PDFs through the app, so reading, splitting and language
detection are the product's own, then:

- `retrieval` asks api/query/retrieval.retrieve, the call every search in the
  product makes, and turns its passages into pages: the order in which each
  page first appears. Scored with NDCG@10 as the paper does (graded: 2 for a
  page with the whole answer, 1 for a page with part of it). Plus the share of
  questions with a right page in the first 5, which is what one search hands
  the model. No model writes anything, so the same code gives the same number.
  As run, it is every question with the reranker, the published number. The
  reranker reads about 13,000 tokens a question, 25 million a full run, so for
  a before-and-after use `--quick`: the same 400 questions every time and the
  reranker off (`--rerank` keeps it). Measured 2026-12-16: random 300s land
  within 3 points of the full 53.7, too loose to publish, fine for comparing
  two runs over the same questions.
- `answers` asks the questions through the API like a person and has a second
  model mark each answer right or wrong against the reference, as the paper
  does. The paper's judge is another model, so compare the totals loosely.

The paper's retrievers were given the benchmark's own page text. Ours reads
the PDFs. That is the honest test of a product and a harder one.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import math
import os
import random
import re
import time
import urllib.request
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Any, Dict, List, Tuple

HF = "https://huggingface.co"
ROWS = "https://datasets-server.huggingface.co/rows"
RESULTS = Path(__file__).resolve().parent / "results"
# Passages asked for, so ten different pages come back even when one page
# fills several places.
DEPTH = 60
# Questions in a --quick run: a fixed draw, so two runs ask the same ones.
QUICK = 400
COLUMNS = {
    "queries": ["query_id", "query", "language", "query_types", "query_format", "content_type", "answer"],
    "qrels": ["query_id", "corpus_id", "score"],
    "corpus": ["corpus_id", "doc_id", "page_number_in_doc"],
}


def _get(url: str) -> bytes:
    for attempt in range(8):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                return r.read()
        except Exception:
            if attempt == 7:
                raise
            time.sleep(3 * (attempt + 1))
    raise AssertionError


def fetch(name: str, out: Path) -> None:
    (out / "pdfs").mkdir(parents=True, exist_ok=True)
    repo = f"vidore/vidore_v3_{name}"
    for config, columns in COLUMNS.items():
        rows: List[dict] = []
        while True:
            page = json.loads(_get(
                f"{ROWS}?dataset={repo.replace('/', '%2F')}&config={config}&split=test"
                f"&offset={len(rows)}&length=100"))
            rows += [{c: r["row"][c] for c in columns} for r in page["rows"]]
            if not page["rows"] or len(rows) >= page["num_rows_total"]:
                break
        (out / f"{config}.json").write_text(json.dumps(rows, ensure_ascii=False))
        print(f"{config}: {len(rows)}")
    for entry in json.loads(_get(f"{HF}/api/datasets/{repo}/tree/main/pdfs")):
        path = out / entry["path"]
        if path.suffix == ".pdf" and not (path.exists() and path.stat().st_size == entry["size"]):
            path.write_bytes(_get(f"{HF}/datasets/{repo}/resolve/main/{entry['path']}"))
            print(path.name)


def load(data: Path) -> Tuple[List[dict], Dict[int, Dict[Tuple[str, int], int]]]:
    """The questions, and for each the pages that answer it with their grade."""
    queries, qrels, corpus = (json.loads((data / f"{c}.json").read_text()) for c in COLUMNS)
    # The benchmark counts pages from 0; we count them as a reader does.
    page = {c["corpus_id"]: (c["doc_id"].lower(), c["page_number_in_doc"] + 1) for c in corpus}
    right: Dict[int, Dict[Tuple[str, int], int]] = defaultdict(dict)
    for q in qrels:
        right[q["query_id"]][page[q["corpus_id"]]] = q["score"]
    return [q for q in queries if right.get(q["query_id"])], right


def ndcg(ranked: List[Tuple[str, int]], grades: Dict[Tuple[str, int], int], k: int = 10) -> float:
    got = sum(grades.get(p, 0) / math.log2(i + 2) for i, p in enumerate(ranked[:k]))
    ideal = sum(g / math.log2(i + 2) for i, g in enumerate(sorted(grades.values(), reverse=True)[:k]))
    return got / ideal if ideal else 0.0


def _pages(found: List[Dict[str, Any]]) -> List[Tuple[str, int]]:
    seen: List[Tuple[str, int]] = []
    for p in found:
        key = (re.sub(r"\.pdf$", "", (p.get("file_name") or "").lower()), p.get("page_number"))
        if key not in seen:
            seen.append(key)
    return seen


def _save(kind: str, name: str, body: dict) -> Path:
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{dt.datetime.now():%Y%m%d-%H%M%S}-vidore-{name}-{kind}.json"
    path.write_text(json.dumps(body, ensure_ascii=False, indent=1))
    return path


def _table(rows: List[dict], by, measures: Tuple[str, ...]) -> None:
    groups: Dict[str, List[dict]] = defaultdict(list)
    for r in rows:
        for key in by(r):
            groups[key].append(r)
    for key in sorted(groups):
        print(f"  {key:<14} n={len(groups[key]):<5}" + "  ".join(
            f"{m} {100 * mean(x[m] for x in groups[key]):.1f}" for m in measures))


async def retrieval(args) -> None:
    if args.quick and not args.rerank:
        os.environ["RERANK_URL"] = "off"  # read when retrieval is imported, below
    from api.query.retrieval import RERANK_URL, retrieve
    from api.repositories.repository_manager import RepositoryManager

    queries, right = load(args.data)
    if args.languages:
        queries = [q for q in queries if q["language"] in args.languages]
    if args.quick and len(queries) > QUICK:
        queries = sorted(random.Random(0).sample(sorted(queries, key=lambda q: q["query_id"]), QUICK),
                         key=lambda q: q["query_id"])
    store, gate, rows = RepositoryManager(), asyncio.Semaphore(args.parallel), []

    async def one(q: dict) -> None:
        async with gate:
            found = await retrieve(store, query=q["query"], user_id=args.user,
                                   workspace_id=args.workspace, top_k=args.depth)
        pages, grades = _pages(found), right[q["query_id"]]
        first = next((i for i, p in enumerate(pages, 1) if p in grades), None)
        rows.append({
            "query_id": q["query_id"], "language": q["language"], "content_type": q["content_type"],
            "format": q["query_format"], "ndcg": ndcg(pages, grades), "first_right": first,
            "in_5": float(bool(first and first <= 5)), "in_10": float(bool(first and first <= 10)),
            # The pages in order, so another ranking can be blended in later
            # without asking again.
            "pages": [f"{f}|{n}" for f, n in pages[:40]],
        })

    await asyncio.gather(*(one(q) for q in queries))
    measures = ("ndcg", "in_5", "in_10")
    summary = {m: round(100 * mean(r[m] for r in rows), 1) for m in measures}
    print(f"{args.set}: {len(rows)} questions, reranker {'on' if RERANK_URL else 'off'}: {summary}")
    _table(rows, lambda r: [r["language"]], measures)
    _table(rows, lambda r: r["content_type"], measures)
    print(_save("retrieval", args.set, {
        "kind": "vidore-retrieval", "set": args.set, "label": args.label, "quick": args.quick,
        "rerank": RERANK_URL or None, "summary": summary, "rows": rows}))


JUDGE = """You mark answers to questions about a set of documents.

Question: {question}

Reference answer, written by people who read the documents:
{reference}

Answer to mark:
{answer}

Is the answer correct? It is correct when it gives the facts of the reference that the question asks for and \
contradicts none of them. Extra true detail, other wording, and another language are fine. A missing key fact, a \
wrong number, or saying the documents do not say is incorrect.

Reply with one word: correct or incorrect."""


async def answers(args) -> None:
    import requests

    from api.evals.run_benchmark import Client, parse_citations
    from api.services.llm_service import _post_json

    queries, right = load(args.data)
    queries = sorted((q for q in queries if q["language"] in (args.languages or ["english"])),
                     key=lambda q: q["query_id"])
    if args.limit and args.limit < len(queries):
        # Evenly through the set, the same ones every time.
        step = len(queries) / args.limit
        queries = [queries[int(i * step)] for i in range(args.limit)]
    url = os.environ["INFERENCE_BASE_URL"].rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {os.environ['MODEL_ACCESS_KEY']}"}
    gate, rows = asyncio.Semaphore(args.parallel), []

    async def one(q: dict) -> None:
        async with gate:
            began = time.time()
            client = Client(args.base_url, args.token, args.workspace)
            for attempt in range(6):
                try:
                    answer = await asyncio.to_thread(client.ask, q["query"])
                    break
                except (requests.RequestException, RuntimeError) as e:
                    answer = f"__ERROR__ {type(e).__name__}: {str(e)[:120]}"
                    await asyncio.sleep(10 * (attempt + 1))
            took = time.time() - began
            body = await _post_json(url, headers, {
                "model": args.judge, "temperature": 0, "max_tokens": 2000,
                "messages": [{"role": "user", "content": JUDGE.format(
                    question=q["query"], reference=q["answer"], answer=answer)}]})
        verdict = ((body or {}).get("choices") or [{}])[0].get("message", {}).get("content") or ""
        cited = {(re.sub(r"\.pdf$", "", f.lower()), p) for f, p in parse_citations(answer)}
        rows.append({
            "query_id": q["query_id"], "language": q["language"], "content_type": q["content_type"],
            "question": q["query"], "reference": q["answer"], "answer": answer, "verdict": verdict.strip()[:40],
            "correct": float(verdict.strip().lower().startswith("correct")),
            "cited_right": float(any(c in right[q["query_id"]] for c in cited)), "seconds": round(took, 1),
        })
        if len(rows) % 10 == 0:
            print(f"{len(rows)}/{len(queries)} correct {100 * mean(r['correct'] for r in rows):.0f}%", flush=True)

    await asyncio.gather(*(one(q) for q in queries))
    measures = ("correct", "cited_right")
    summary = {m: round(100 * mean(r[m] for r in rows), 1) for m in measures}
    summary["median_seconds"] = sorted(r["seconds"] for r in rows)[len(rows) // 2]
    unmarked = [r["query_id"] for r in rows if not r["verdict"].lower().startswith(("correct", "incorrect"))]
    print(f"{args.set}: {len(rows)} answers: {summary}; unmarked {unmarked}")
    _table(rows, lambda r: [r["language"]], measures)
    _table(rows, lambda r: r["content_type"], measures)
    print(_save("answers", args.set, {
        "kind": "vidore-answers", "set": args.set, "label": args.label, "judge": args.judge,
        "summary": summary, "rows": rows}))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["fetch", "retrieval", "answers"])
    ap.add_argument("--set", default="hr", help="hr, finance_en, finance_fr, energy, ...")
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--workspace", type=int)
    ap.add_argument("--user", type=int, default=1)
    ap.add_argument("--languages", nargs="*", help="english french spanish italian german portuguese")
    ap.add_argument("--parallel", type=int, default=4)
    ap.add_argument("--depth", type=int, default=DEPTH, help="passages asked for; with a reranker, what it reads")
    ap.add_argument("--label", default="")
    ap.add_argument("--base-url")
    ap.add_argument("--token", default=os.getenv("BENCH_TOKEN"))
    ap.add_argument("--limit", type=int)
    ap.add_argument("--quick", action="store_true", help=f"retrieval: the same {QUICK} questions, reranker off")
    ap.add_argument("--rerank", action="store_true", help="with --quick: keep the reranker on")
    ap.add_argument("--judge", default="deepseek-ai/DeepSeek-V3.2")
    args = ap.parse_args()
    if args.what == "fetch":
        fetch(args.set, args.data)
    else:
        asyncio.run({"retrieval": retrieval, "answers": answers}[args.what](args))


if __name__ == "__main__":
    main()
