"""Write the scores the home page publishes, from measured runs only.

    python3 api/evals/publish_scores.py                 # last five gate runs + newest multilingual run
    python3 api/evals/publish_scores.py --checks 5 --multilingual <run.json>

Writes frontend/src/publishedScores.json, which the home page reads. Run it
after `release_gate.py record` on a release, and after a new multilingual run.

WHY THIS EXISTS
The home page shows our benchmark scores, weak spots included. Copied by hand
they go stale the first release somebody forgets, and a published number that
no run produced is worse than no number. Every figure here is computed from a
saved run file, and the file names are written next to them.

WHAT IT PUBLISHES
One measure everywhere: questions answered with the right page cited, the mean
of the passes. A gate run is one pass since 2026-12-16 and one pass moves by about
3, so the last five are averaged: the newest alone would publish luck (small
business went 18, then 22, on 2026-12-29 and 30). Small business also says how many of the
questions the documents do not cover were declined, in every pass. The
multilingual run is split into questions asked in the document's own language
and questions asked in another, and per asking language.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from statistics import mean

import yaml

REPO = Path(__file__).resolve().parents[2]
RESULTS = REPO / "api" / "evals" / "results"
OUT = REPO / "frontend" / "src" / "publishedScores.json"

LANGUAGE_NAMES = {
    "en": "English", "zh": "Chinese", "es": "Spanish", "fr": "French",
    "pt": "Portuguese", "de": "German", "it": "Italian", "nl": "Dutch",
    "ko": "Korean", "vi": "Vietnamese", "ru": "Russian",
}


def _passes(run: dict) -> list[list[dict]]:
    return [one["results"] if isinstance(one, dict) else one for one in run.get("runs") or []]


def _right_page(answers: list[dict]) -> int:
    return sum(1 for a in answers if a.get("kind", "grounded") == "grounded" and a.get("cited_correctly"))


def _round(x: float) -> float:
    return round(x, 1)


def gate_suites(checks: int) -> tuple[dict, list[dict]]:
    """Each question set, as the mean of its newest gate runs."""
    suites, days = [], []
    for name in ("hvac", "smb"):
        files = sorted(RESULTS.glob(f"*-gate-{name}.json"))[-checks:]
        if not files:
            sys.exit(f"no {name} gate runs in {RESULTS}")
        runs = [json.loads(p.read_text()) for p in files]
        passes = [one for run in runs for one in _passes(run)]
        grounded = [a for a in passes[0] if a.get("kind", "grounded") == "grounded"]
        refusals = [a for a in passes[0] if a.get("kind") == "refusal"]
        days += [run["finished_utc"][:10] for run in runs]
        suites.append({
            "spec": runs[-1]["spec"],
            "rightPage": _round(mean(_right_page(p) for p in passes)),
            "spread": [_right_page(p) for p in passes],
            "of": len(grounded),
            "refusals": len(refusals),
            "refusalsDeclinedEveryPass": all(
                a["passed"] for p in passes for a in p if a.get("kind") == "refusal"
            ) if refusals else None,
            "runs": [{"source": str(p.relative_to(REPO))} for p in files],
        })
    return {"from": min(days), "to": max(days)}, suites


def multilingual(run_path: Path) -> dict:
    run = json.loads(run_path.read_text())
    spec = yaml.safe_load((REPO / "api" / "evals" / run["spec"]).read_text())
    questions = {q["id"]: q for q in spec["questions"]}

    def same_language(qid: int) -> bool:
        q = questions[qid]
        docs = [d.strip() for d in str(q["doc_language"]).split(",")]
        return q["language"] in docs

    passes = _passes(run)
    ids = [a["id"] for a in passes[0]]

    def mean_right(filter_ids: set) -> float:
        return _round(mean(sum(1 for a in p if a["id"] in filter_ids and a.get("cited_correctly")) for p in passes))

    same = {i for i in ids if same_language(i)}
    cross = set(ids) - same
    languages = []
    for code in LANGUAGE_NAMES:
        mine = {i for i in ids if questions[i]["language"] == code}
        if mine:
            languages.append({"name": LANGUAGE_NAMES[code], "rightPage": mean_right(mine), "of": len(mine)})
    languages.sort(key=lambda l: (-(l["rightPage"] / l["of"]), l["name"]))
    return {
        "spec": run["spec"],
        "rightPage": mean_right(set(ids)),
        "of": len(ids),
        "sameLanguage": {"rightPage": mean_right(same), "of": len(same)},
        "otherLanguage": {"rightPage": mean_right(cross), "of": len(cross)},
        "languages": languages,
        "date": dt.datetime.fromisoformat(run["finished_utc"]).date().isoformat(),
        "source": str(run_path.relative_to(REPO)),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--checks", type=int, default=5, help="how many of the newest gate runs to average")
    ap.add_argument("--multilingual", type=Path, help="multilingual answer run (default: the newest)")
    args = ap.parse_args()

    ml = args.multilingual or next(
        (p for p in sorted(RESULTS.glob("*.json"), reverse=True)
         if isinstance(r := json.loads(p.read_text()), dict) and r.get("spec") == "multilingual_benchmark.yaml"
         and r.get("kind") != "retrieval" and not r.get("only")),
        None)
    if ml is None:
        sys.exit("no complete multilingual run in results")

    measured, suites = gate_suites(args.checks)
    out = {
        "measured": measured,
        "suites": {s["spec"]: s for s in suites},
        "multilingual": multilingual(ml.resolve()),
        "_note": "Generated by api/evals/publish_scores.py from saved runs. Do not edit by hand.",
    }
    OUT.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {OUT.relative_to(REPO)} from the last {args.checks} gate runs and {ml.name}")
    print(json.dumps({k: (v["rightPage"], v["of"]) for k, v in out["suites"].items()}),
          out["multilingual"]["sameLanguage"], out["multilingual"]["otherLanguage"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
