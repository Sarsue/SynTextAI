"""Nothing that changes how an answer is made reaches production unmeasured.

    python3 api/evals/release_gate.py record HVAC.json SMB.json RETRIEVAL_HVAC.json RETRIEVAL_SMB.json
    python3 api/evals/release_gate.py check  <commit> <base commit>

WHY THIS EXISTS

Agentic retrieval shipped on 2026-09-28 without either benchmark being run,
the week after 9e716fd had shown a change of exactly that kind could take the
HVAC set from 14/20 to 9/20. It took it to 7/20, found on 2026-10-15. "Run the
benchmark before changing retrieval" was already written down. A rule that
depends on remembering it is a habit; this makes it a step.

HOW IT WORKS

`record` is run on the host after both benchmarks, one pass each, on
COMMITTED code. It checks the runs are complete and newer than the last
commit to the answer path, re-scores every pass's saved answers under the
question sets as they are now, compares the mean against the floors below,
and on a pass
writes a stamp named after the answer path's content (the git trees of
WATCHED at HEAD), into the git-ignored results folder.

`check` is run by .githooks/pre-push on a push to master. If the answer path
in the pushed commit is identical to what production already runs, it passes.
Otherwise it needs a passing stamp for exactly that content. A merge commit
or a rebase that leaves those files alone keeps its stamp; any edit to them
needs a new run.

WHAT IT CANNOT SEE

Model settings live in the production env (the ENV_FILE_CONTENT secret), not
in these files. Changing COORDINATOR_MODEL there changes every answer and
passes this gate. Run the benchmarks against the new setting first anyway.

The benchmarks run against the local stack, so the stamp says the code passed
there. Production's models are the same; its documents are not.

Escape hatch: SKIP_BENCH_GATE=1 git push. It prints why that is a bad idea and
lets the push through, because a production outage fix must never wait 45
minutes for a benchmark.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from statistics import mean

REPO = Path(__file__).resolve().parents[2]
STAMPS = REPO / "api" / "evals" / "results" / "gate"
RESULTS = STAMPS.parent

# Runs kept per question set and kind (answers, retrieval): a before, an after
# and a rerun. Osas, 2026-12-09: "dont save every run"; 85 files had piled up,
# most of them one-off experiments nobody would open again.
KEEP_PER_SET = 3


def prune_results() -> list[Path]:
    """Delete all but the newest KEEP_PER_SET runs of each question set.

    Never deletes the newest gate record or a run it names, a run the home
    page's published scores name, nor a file without a timestamp name, such as
    parity_baseline.json. Older gate records go: they vouch for code that has
    since changed. Returns what it deleted."""
    gates = sorted(STAMPS.glob("*.json"), key=lambda p: json.loads(p.read_text()).get("recorded_utc", ""))
    keep = set()
    if gates:
        keep = {(REPO / r).resolve() for r in json.loads(gates[-1].read_text()).get("runs", [])}
    # And every run the home page's numbers name as their source. On
    # 2026-12-09 the first cleanup deleted the multilingual one.
    published = REPO / "frontend" / "src" / "publishedScores.json"
    if published.exists():
        import re
        keep |= {(REPO / f).resolve() for f in re.findall(r'"source": "([^"]+)"', published.read_text())}
    groups: dict[tuple, list[Path]] = {}
    for path in RESULTS.glob("[0-9]" * 8 + "-*.json"):
        try:
            run = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(run, dict):
            continue
        kind = "retrieval" if run.get("kind") == "retrieval" else "answers"
        groups.setdefault((run.get("spec"), kind), []).append(path)
    gone = [g for g in gates[:-1]]
    for paths in groups.values():
        paths.sort(key=lambda p: p.name)
        gone += [p for p in paths[:-KEEP_PER_SET] if p.resolve() not in keep]
    for p in gone:
        p.unlink()
    return gone

# Everything an answer passes through: ingestion, search, the agents, the
# composer and verifier, every model call, the worker that runs them.
WATCHED = [
    # Chunking (core/utils.py) decides what a search can find at all. It was
    # missing until 2026-10-15, so a chunker change passed this gate unmeasured.
    "api/core",
    # Search moved here from api/repositories on 2026-12-02 (the SearchIndex
    # interface). Unlisted, a change to ranking would have passed unmeasured.
    "api/search",
    "api/agents",
    # The modules of 2026-12-09. Files moved out of api/processors, api/core and
    # api/search into these, and until 2026-12-12 nothing here watched them.
    "api/query",
    "api/ingestion",
    "api/language",
    "api/operations",
    "api/workflows",
    "api/rag",
    "api/services",
    "api/repositories",
    "api/workers",
]

# One pass. Osas, 2026-12-16: "dont ask 3 times just once", to spend fewer
# tokens per release. The floors below already sit about 3 under the mean,
# which is the swing of one pass, so a single pass of good code clears them.
# What one pass cannot do is tell a 1-question change from noise: for a
# before-and-after on purpose, run --repeat 3 by hand.
MIN_REPEAT = 1

# Floors on the mean of the passes run (one, since 2026-12-16), per question set, as scored by today's
# rules. Set 2026-10-15 from 331b9d4 (retries, fallback, marker fix), three
# passes each:
#
#     hvac       passed 14, 14, 13 of 20     citations 15, 15, 15 of 19
#     citation   passed 17, 17, 18 of 31     citations 17, 15, 16 of 27
#
# A single pass moves by about 3, so a floor at the mean would fail good code
# a third of the time. These sit about 3 below it: they catch a regression
# the size of the one that shipped on 2026-09-28 (7 of 20), not a difference
# of one question. Raise them when a measured improvement lands.
# Retrieval, scored on its own by retrieval_check.py: questions whose cited
# pages come back in the top 5 of a search for the question. Deterministic (no
# model runs), so the floor is the measured value, not 3 below it: a drop of
# one is a real change. Measured 2026-10-16 at 1a4da14, corpora re-ingested.
#
# Reset 2026-12-02 to 17 and 18, approved by Osas. The 19s predate Docling
# replacing the document reader (accepted 2026-11-27, live on master since
# 2026-11-30): with it, HVAC misses questions 13, 14 and 16 (vector diagram
# pages Docling cannot read as text) and the citation set lands 18. Production
# was already at these values, and search_parity showed the SearchIndex move
# changed no search at all, so the reset records where retrieval stands, not a
# regression. Raise them when vision for diagrams lands.
RETRIEVAL_FLOORS = {
    "hvac_benchmark.yaml": 17,
    "citation_benchmark.yaml": 18,
}

FLOORS = {
    "hvac_benchmark.yaml": {"questions": 20, "citations_correct": 12, "passed": 11},
    "citation_benchmark.yaml": {"questions": 31, "citations_correct": 13, "passed": 14},
}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, check=True,
                          capture_output=True, text=True).stdout.strip()


def answer_path_key(rev: str) -> str:
    trees = []
    for path in WATCHED:
        try:
            trees.append(f"{path}:{git('rev-parse', f'{rev}:{path}')}")
        except subprocess.CalledProcessError:
            trees.append(f"{path}:absent")
    return hashlib.sha256("\n".join(trees).encode()).hexdigest()[:20]


def _rescored(spec: str, run: dict) -> dict:
    """Each pass re-scored from its saved answers under the question set as it
    is now. A run is judged by today's rules, so correcting an expectation
    (as on 2026-10-15) never leaves a stamp vouching for numbers the current
    benchmark would not give. No model calls: the answers are in the file."""
    sys.path.insert(0, str(REPO))
    import yaml
    from api.evals.run_benchmark import score

    questions = {q["id"]: q for q in yaml.safe_load((REPO / "api" / "evals" / spec).read_text())["questions"]}
    spread = {"citations_correct": [], "passed": []}
    for one in run.get("runs") or []:
        answers = one["results"] if isinstance(one, dict) else one
        scored = [score(questions[r["id"]], r["answer"]) for r in answers if r["id"] in questions]
        spread["passed"].append(sum(1 for r in scored if r["passed"]))
        spread["citations_correct"].append(
            sum(1 for r in scored if r["kind"] == "grounded" and r.get("cited_correctly")))
    return spread


def _last_answer_path_commit() -> dt.datetime:
    return dt.datetime.fromisoformat(git("log", "-1", "--format=%cI", "HEAD", "--", *WATCHED))


def _spec_of(run: dict) -> str:
    if run.get("spec"):
        return run["spec"]
    # Runs from before the runner recorded its spec: the two sets differ in size.
    n = (run.get("totals") or {}).get("questions")
    return next((s for s, f in FLOORS.items() if f["questions"] == n), "unknown")


def _finished(run: dict) -> dt.datetime:
    if run.get("finished_utc"):
        return dt.datetime.fromisoformat(run["finished_utc"])
    # Older runs: `when` is the container's clock, which is UTC.
    return dt.datetime.strptime(run["when"], "%Y%m%d-%H%M%S").replace(tzinfo=dt.timezone.utc)


def record(paths: list[str]) -> int:
    dirty = git("status", "--porcelain", "--", *WATCHED)
    if dirty:
        print("The answer path has uncommitted changes. Commit, re-run the "
              "benchmarks, then record: a stamp must vouch for code that exists.\n" + dirty)
        return 1
    # The last commit that changed the answer path, not HEAD: committing the
    # overview or a benchmark fix after a run does not make the run stale.
    committed = _last_answer_path_commit()

    runs = {}
    retrieval = {}
    for p in paths:
        run = json.loads(Path(p).read_text())
        if run.get("kind") == "retrieval":
            if dt.datetime.fromisoformat(run["finished_utc"]) < committed:
                print(f"{p}: finished before the answer path's last commit")
                return 1
            retrieval[run["spec"]] = run
            continue
        spec = _spec_of(run)
        problems = []
        if spec not in FLOORS:
            problems.append("not a gated question set")
        if run.get("only"):
            problems.append(f"ran only questions {run['only']}")
        if (run.get("repeat") or 1) < MIN_REPEAT:
            problems.append(f"{run.get('repeat', 1)} pass(es); need {MIN_REPEAT}")
        if spec in FLOORS and (run.get("totals") or {}).get("questions") != FLOORS[spec]["questions"]:
            problems.append("question count does not match the set")
        if _finished(run) < committed:
            problems.append("finished before the answer path's last commit, so it measured older code")
        if problems:
            print(f"{p}: " + "; ".join(problems))
            return 1
        if len(run.get("runs") or []) < MIN_REPEAT:
            problems.append("the file does not hold every pass's answers")
            print(f"{p}: " + "; ".join(problems))
            return 1
        runs[spec] = run

    missing = [s for s in FLOORS if s not in runs]
    missing += [f"retrieval_check of {s}" for s in RETRIEVAL_FLOORS if s not in retrieval]
    if missing:
        print("Need a run of every set. Missing: " + ", ".join(missing))
        return 1

    ok = True
    summary = {}
    for spec, run in runs.items():
        floor = FLOORS[spec]
        for metric in ("citations_correct", "passed"):
            spread = _rescored(spec, run)[metric]
            got = mean(spread)
            need = floor[metric]
            good = got >= need
            ok &= good
            summary[f"{spec}:{metric}"] = {"mean": round(got, 2), "spread": spread, "floor": need}
            print(f"  {spec:26} {metric:18} mean {got:5.2f}  passes {spread}  "
                  f"floor {need}  {'ok' if good else 'BELOW FLOOR'}")

    for spec, run in retrieval.items():
        got, need = run["found_at_5"], RETRIEVAL_FLOORS[spec]
        good = got >= need
        ok &= good
        summary[f"{spec}:retrieval_found_at_5"] = {"value": got, "floor": need, "missed": run["missed"]}
        print(f"  {spec:26} {'retrieval top 5':18} {got:5} of {run['questions']}  "
              f"floor {need}  {'ok' if good else 'BELOW FLOOR'}")

    if not ok:
        print("\nBelow the floor. Not stamped.")
        return 1

    key = answer_path_key("HEAD")
    STAMPS.mkdir(parents=True, exist_ok=True)
    (STAMPS / f"{key}.json").write_text(json.dumps({
        "commit": git("rev-parse", "HEAD"),
        "answer_path": key,
        "recorded_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "runs": [str(p) for p in paths],
        "summary": summary,
    }, indent=2))
    print(f"\nStamped {key} for {git('rev-parse', '--short', 'HEAD')}.")
    return 0


def check(rev: str, base: str) -> int:
    key = answer_path_key(rev)
    if base and answer_path_key(base) == key:
        return 0
    if (STAMPS / f"{key}.json").exists():
        return 0
    print(
        "\nrelease gate: this push changes how answers are made "
        f"({', '.join(WATCHED)}) and no benchmark has passed on this code.\n\n"
        "  1. commit, with the local stack running on it\n"
        "  2. run both benchmarks once (docs/ENGINEERING_OVERVIEW.md, Ship)\n"
        "  3. api/evals/retrieval_check.py for each set (in the container)\n"
        "  4. python3 api/evals/release_gate.py record <hvac.json> <smb.json> <both retrieval json>\n\n"
        "An outage fix that cannot wait: SKIP_BENCH_GATE=1 git push, and run the\n"
        "benchmarks straight after.\n"
    )
    return 1


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "record":
        return record(sys.argv[2:])
    if len(sys.argv) in (3, 4) and sys.argv[1] == "check":
        return check(sys.argv[2], sys.argv[3] if len(sys.argv) == 4 else "")
    print(__doc__.split("\n\n")[1])
    return 2


if __name__ == "__main__":
    sys.exit(main())
