"""Does search return exactly what it returned before? Ranked results, compared.

    # Record the current results (embeds each question once and saves it):
    docker exec -w /app syntextaiapp-local python -m api.evals.search_parity record \\
        --out api/evals/results/parity_baseline.json

    # Later, rerun the same searches with the saved embeddings and compare:
    docker exec -w /app syntextaiapp-local python -m api.evals.search_parity compare \\
        --baseline api/evals/results/parity_baseline.json

WHY THIS EXISTS
retrieval_check scores whether the right page lands in the top 5 or 25. That is
the right question for a change meant to improve search, and too coarse for a
change meant to alter nothing: a refactor that reorders ranks 7 and 9 passes it.
This compares the full ranked list, chunk by chunk and score by score.

It is also the yardstick for a second search engine (SQLite) against Postgres,
where "identical" becomes "how close" and the report says by how much.

The question embeddings are computed once and saved with the baseline, so a
comparison makes no embedding calls and cannot pick up noise from the embedding
service. Each question is searched in the three scopes the callers use: one
workspace, a list of accessible workspaces, and a single document.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

import yaml

from api.repositories.repository_manager import RepositoryManager

SPECS = [
    ("api/evals/hvac_benchmark.yaml", 7354),
    ("api/evals/citation_benchmark.yaml", 4219),
]
TOP_K = 25


async def _search(store: RepositoryManager, query: str, embedding, scope: dict):
    """One search through the app's search engine."""
    return await store.search_index.search(
        user_id=0, query=query, query_embedding=embedding, top_k=TOP_K, **scope
    )


def _row(r: dict) -> list:
    return [r["chunk_id"], r["file_id"], r.get("page_number"), round(float(r["hybrid_score"]), 9)]


async def _first_file(store: RepositoryManager, workspace_id: int) -> int:
    from sqlalchemy import text

    async with store.file_repo.get_async_session() as session:
        return (
            await session.execute(
                text("SELECT min(id) FROM files WHERE workspace_id = :w"), {"w": workspace_id}
            )
        ).scalar_one()


def _scopes(workspace_id: int, file_id: int) -> dict:
    return {
        "workspace": {"workspace_id": workspace_id},
        "accessible": {"accessible_workspace_ids": [workspace_id]},
        "document": {"workspace_id": workspace_id, "file_id": file_id},
    }


async def record(out: Path) -> None:
    from api.services.llm_service import get_text_embedding

    store = RepositoryManager()
    cases = []
    for spec, workspace_id in SPECS:
        questions = yaml.safe_load(Path(spec).read_text())["questions"]
        file_id = await _first_file(store, workspace_id)
        for q in questions:
            embedding = await get_text_embedding(q["question"])
            for name, scope in _scopes(workspace_id, file_id).items():
                rows = await _search(store, q["question"], embedding, scope)
                cases.append({
                    "spec": spec, "id": q["id"], "scope": name, "query": q["question"],
                    "scope_args": scope, "embedding": embedding,
                    "rows": [_row(r) for r in rows],
                })
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(cases))
    print(f"recorded {len(cases)} searches to {out}")


async def compare(baseline: Path) -> int:
    store = RepositoryManager()
    cases = json.loads(baseline.read_text())
    differ = 0
    for c in cases:
        rows = [_row(r) for r in await _search(store, c["query"], c["embedding"], c["scope_args"])]
        if rows != c["rows"]:
            differ += 1
            before = [r[0] for r in c["rows"]]
            after = [r[0] for r in rows]
            print(f"DIFFERENT {c['spec']} q{c['id']} {c['scope']}: "
                  f"{len(before)} -> {len(after)} rows, same order={before == after}")
    print(f"{len(cases) - differ} of {len(cases)} searches identical")
    return 1 if differ else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record")
    r.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("compare")
    c.add_argument("--baseline", type=Path, required=True)
    args = ap.parse_args()
    if args.cmd == "record":
        asyncio.run(record(args.out))
        return 0
    return asyncio.run(compare(args.baseline))


if __name__ == "__main__":
    raise SystemExit(main())
