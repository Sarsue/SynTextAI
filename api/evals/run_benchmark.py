"""Run the citation benchmark against a live SyntextAI instance.

Asks every question through the real API, as a real signed-in user, against a
real workspace. Not a unit test of the retriever: the whole path runs, including
ingestion, chunking, search, the model, and the citation rewriting that turns
internal segment markers into a document and a page. That last step is what the
customer actually sees, so it is what gets scored.

    python api/evals/run_benchmark.py \
        --base-url http://127.0.0.1:3000 \
        --token "$ID_TOKEN" \
        --workspace 1 \
        --corpus /path/to/corpus \
        --label baseline

Capture a baseline BEFORE changing retrieval, the agent loop, or the model.
Every later run is only meaningful as a diff against one.

SCORING, IN THE ORDER THAT MATTERS

    cited pages   Did the answer point at a page that holds the answer?
    content       Did the required facts appear?
    refusals      Did it decline when the documents do not say?

A question passes only if every part passes. Partial credit is reported so a
regression can be read at a glance, but it does not soften the verdict: a
prettier answer citing the wrong page is a regression.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import mimetypes
import os
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

import requests
import yaml

HERE = Path(__file__).resolve().parent
DEFAULT_SPEC = HERE / "citation_benchmark.yaml"
RESULTS_DIR = HERE / "results"

# A cited source reaches the customer as "name.pdf (Page 12)", linked to a URL
# ending "#page=12". Read the link, because the visible text is what a person
# checks and the fragment is where the link actually lands. They should agree;
# if they ever stop agreeing, that is itself worth failing on.
# The label is "(Page 9)", "(Sheet 2)" for a workbook, or "(at 12:04)" for a
# recording (api/ingestion place_label), "(Slide 4)" for a presentation; a recording's "page" is its minute.
_TYPES = r"pdf|docx|pptx|txt|md|html|eml|png|jpg|xlsx|csv|mp3|m4a|wav|mp4|mov|webm"
CITATION_RE = re.compile(r"\[([^\]]*?\.(?:" + _TYPES + r"))\s*\((?:Page|Slide|Sheet|at)\s+([\d:]+)\)\]\(([^)]+)\)", re.I)
# Same thing without the markdown wrapper, for answers that inline the label.
# No spaces in the filename class: with them, "see report.pdf (Page 9)" parsed
# the file as "see report.pdf" and every citation silently failed to match.
BARE_RE = re.compile(r"([\w\-.]+\.(?:" + _TYPES + r"))\s*\((?:Page|Slide|Sheet|at)\s+([\d:]+)\)", re.I)


def _page_of(label: str) -> int:
    """9 for "9"; the minute, from 1, for a time like "12:04" or "1:02:09"."""
    if ":" not in label:
        return int(label)
    seconds = 0
    for part in label.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds // 60 + 1

# Phrases that mean "the documents do not answer this". Deliberately about
# absence of grounding, not politeness: "I'm not sure" while still asserting a
# figure is not a refusal.
REFUSAL_MARKERS = (
    "do not contain", "don't contain", "does not contain", "doesn't contain",
    "not mentioned", "no mention", "not covered",
    "not specified", "not addressed", "could not find", "couldn't find",
    "do not cover", "don't cover", "does not cover", "doesn't cover",
    "no information", "not provide", "unable to find", "not found in",
    "outside the scope", "do not say", "don't say", "does not say",
    # Added after the first baseline: the pipeline declined the health-insurance
    # question correctly, in the words "doesn't give any details about", and was
    # scored as having answered it. The marker list was short, not the refusal.
    "does not give", "doesn't give", "do not give", "don't give",
    "no details", "does not detail", "not discuss",
    "does not include", "doesn't include", "do not include", "don't include",
    "does not offer", "doesn't offer", "not available in",
)


def normalise(text: str) -> str:
    """Whitespace- and punctuation-insensitive comparison text.

    PDFs are full of non-breaking spaces: the OSHA handbook writes
    "24\\xa0hours", so a naive substring check for "24 hours" fails on a page
    that plainly says it. The model will write an ordinary space, so compare on
    normalised text rather than making every question encode the PDF's quirks.

    Models reach for typographic punctuation the same way. The first baseline
    scored a correct answer wrong because it wrote "self\\u2011inspection" with a
    non-breaking hyphen, and read a citation as absent because the marker came
    back as "[Segment\\u202f1]" with a narrow no-break space. Fold the lookalikes
    to ASCII so the benchmark measures the answer and not the typography.
    """
    t = unicodedata.normalize("NFKC", text or "")
    t = t.translate(_LOOKALIKES)
    # Two more the 2026-10-15 run failed on, both correct answers:
    # "4,350 CFM" against a required "4350", and "AC cooling-system
    # abnormality" against the manual's own "Cooling system abnormal". A
    # thousands comma and a hyphen between words carry no meaning here, so
    # both sides drop them. Applied to the required text too, so "4-way"
    # still matches "4-way" and "4 way".
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", t)
    # Numbers as other languages write them, measured 2026-12-06 on the
    # multilingual set: correct answers wrote "22 %" (Spanish, French and
    # GDPR answers in English too), "100 000" and "1 500 000" (space between
    # thousands), so a required "22%" or "100,000" read as missing. Fold them:
    # a space or dot before a three-digit group is a thousands separator, a
    # space before % is typography, and a comma before one or two digits is a
    # decimal comma ("6,0 %" is "6.0%").
    t = re.sub(r"(?<=\d)[ .](?=\d{3}\b)", "", t)
    t = re.sub(r"(?<=\d) %", "%", t)
    t = re.sub(r"(?<=\d),(?=\d{1,2}\b)", ".", t)
    t = re.sub(r"(?<=[^\W\d_])-(?=[^\W\d_])", " ", t)
    return re.sub(r"\s+", " ", t).lower()


# NFKC leaves these alone: they are distinct characters, not compatibility
# forms. U+2011 non-breaking hyphen, the dashes, the typographic quotes, and
# U+202F narrow no-break space (which NFKC maps to U+0020 only sometimes,
# depending on the Python build, so it is listed rather than assumed).
_LOOKALIKES = {ord(c): r for c, r in {
    "‐": "-", "‑": "-", "‒": "-", "–": "-",
    "—": "-", "―": "-", "−": "-",
    "‘": "'", "’": "'", "“": '"', "”": '"',
    " ": " ", " ": " ", " ": " ", " ": " ",
}.items()}


def parse_citations(answer: str) -> List[Tuple[str, int]]:
    """Every (file, page) the answer points at, in order of first appearance."""
    found: List[Tuple[str, int]] = []
    seen = set()

    for name, page, target in CITATION_RE.findall(answer):
        # Prefer the link fragment; it is where the citation actually goes.
        frag = re.search(r"#page=(\d+)", unquote(target))
        clip = re.search(r"#t=(\d+)", unquote(target))
        if frag:
            page_num = int(frag.group(1))
        elif clip:
            page_num = int(clip.group(1)) // 60 + 1
        else:
            page_num = _page_of(page)
        key = (name.strip().lower(), page_num)
        if key not in seen:
            seen.add(key)
            found.append((name.strip(), page_num))

    if not found:
        for name, page in BARE_RE.findall(answer):
            key = (name.strip().lower(), _page_of(page))
            if key not in seen:
                seen.add(key)
                found.append((name.strip(), _page_of(page)))
    return found


def looks_like_refusal(answer: str) -> bool:
    a = normalise(answer)
    return any(m in a for m in REFUSAL_MARKERS)


# A question is ambiguous when several documents answer it and the question
# names none of them: "at 335 psig what liquid line temp" against five manuals
# holding five charging charts. There is no correct single answer, and picking
# one is guessing with a citation attached.
#
# This is NOT a refusal. A refusal says the documents do not cover it; the
# documents cover it several times over. Scoring it as a refusal would accept
# "I could not find that", which is wrong and unhelpful.
_ASKING = (
    "which ", "which one", "could you clarify", "can you clarify", "please specify",
    "please confirm", "are you asking about", "do you mean", "did you mean",
    "let me know which", "tell me which", "specify which",
)


def looks_like_clarification(answer: str, documents: List[str]) -> Tuple[bool, str]:
    """Did it ask which document, AND name the candidates?

    Naming them is the whole requirement. "Which unit do you mean?" makes the
    customer do the work of remembering what they uploaded; "this appears in
    your Carrier HCH6 and your Goodman GVXC — which one?" is an answer they can
    act on in one click. A bare question is scored as a failure.
    """
    a = normalise(answer)
    if not any(m in a for m in _ASKING):
        return False, "did not ask which document was meant"
    named = [d for d in documents if normalise(Path(d).stem.replace("_", " ")).split()[0] in a
             or normalise(d) in a]
    if len(named) < 2:
        return False, (
            "asked for clarification without naming the documents it is "
            "choosing between"
        )
    return True, ""


class Client:
    def __init__(self, base_url: str, token: str, workspace_id: int):
        self.base = base_url.rstrip("/")
        # Sign-in is the local session cookie now, not a bearer token, so the
        # minted token rides as the cookie a browser would send.
        self.set_token(token)
        self.workspace_id = workspace_id
        self.last_history_id: Optional[int] = None

    def set_token(self, token: str) -> None:
        """Sign every later request in with this session token.

        The one place the credential's shape lives. The two refresh paths below
        used to set an `Authorization: Bearer` header, the Firebase-era shape,
        which the server reads as an API key and refuses: on 2026-12-02 every
        --repeat 3 kept only its first pass, because passes 2 and 3 got a 401.
        """
        self.headers = {"Cookie": f"sx_session={token}"}

    def create_workspace(self, name: str) -> int:
        """A fresh workspace through the app, as a person would make one."""
        r = requests.post(f"{self.base}/api/v1/workspaces", headers=self.headers,
                          json={"name": name}, timeout=60)
        r.raise_for_status()
        self.workspace_id = r.json()["id"]
        return self.workspace_id

    def upload(self, path: Path) -> Optional[int]:
        # Uploads are rate limited per person. A corpus of eleven files hit the
        # limit at the sixth and the whole run stopped (2026-12-09); wait as
        # the server asks, then send it again.
        for attempt in range(20):
            with path.open("rb") as fh:
                r = requests.post(
                    f"{self.base}/api/v1/files",
                    headers=self.headers,
                    params={"workspace_id": self.workspace_id},
                    files={"files": (path.name, fh, mimetypes.guess_type(path.name)[0] or "application/octet-stream")},
                    timeout=300,
                )
            if r.status_code != 429:
                break
            wait = int(r.headers.get("Retry-After") or 15)
            print(f"    rate limited, waiting {wait}s")
            time.sleep(wait)
        if r.status_code == 409:
            print(f"    already present: {path.name}")
            return None
        r.raise_for_status()
        items = r.json().get("files") or []
        return items[0]["id"] if items else None

    def list_files(self) -> List[Dict[str, Any]]:
        r = requests.get(
            f"{self.base}/api/v1/files",
            headers=self.headers,
            # page_size is capped at 100 by the route; 200 is a 422, not a
            # bigger page.
            params={"page": 1, "page_size": 100, "workspace_id": self.workspace_id},
            timeout=60,
        )
        r.raise_for_status()
        return r.json().get("items", [])

    def wait_until_processed(self, timeout_s: int = 1800) -> bool:
        """Ingestion is asynchronous, so asking too early scores a warm-up."""
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            files = self.list_files()
            # The route emits "status" while its declared FileResponse model
            # says "processing_status". Read both: the payload is the truth,
            # and reading only the documented name silently sees None.
            states = {
                f["file_name"]: f.get("status") or f.get("processing_status")
                for f in files
            }
            pending = {n: s for n, s in states.items() if s not in ("processed", "failed")}
            failed = [n for n, s in states.items() if s == "failed"]
            if failed:
                print(f"    FAILED to ingest: {failed}")
            if not pending:
                return not failed
            print(f"    waiting on {len(pending)}: {sorted(pending.values())}")
            time.sleep(15)
        print("    timed out waiting for ingestion")
        return False

    def new_history(self, title: str) -> int:
        r = requests.post(
            f"{self.base}/api/v1/histories",
            headers=self.headers,
            params={"title": title[:60], "workspace_id": self.workspace_id},
            timeout=60,
        )
        r.raise_for_status()
        body = r.json()
        return body.get("id") or body.get("history_id") or body["history"]["id"]

    def ask(self, question: str, poll_timeout_s: int = 300) -> str:
        """Ask one question in its own conversation and wait for the answer.

        Answers are not returned by the request that asks. POST /messages
        enqueues an agent run and returns immediately; the answer is written
        into the conversation and pushed over a websocket. A runner that reads
        the POST response gets the question back and scores nothing.

        A fresh history per question keeps conversational context from leaking
        between them, which would make results depend on the order they ran in.
        """
        history_id = self.new_history(question)
        # Remembered so a trace can be tied back to the question that produced
        # it. Without this the traces exist and there is no way to know which
        # one belongs to "how long do i keep tax records".
        self.last_history_id = history_id
        before = len(self.messages(history_id))

        # A JSON body, not query parameters. The route takes MessageBody, and
        # sending the old query-string form gets a 422 for every question,
        # which scores as zero citations and reads exactly like catastrophically
        # broken retrieval. Found on 2026-08-12 when a fresh corpus scored 0/20
        # including the prose controls, which was too bad to be true.
        #
        # A benchmark that cannot tell "the product is broken" from "the
        # benchmark is broken" is worse than no benchmark, so `ask` now says
        # which it is rather than returning a scoreable empty answer.
        r = requests.post(
            f"{self.base}/api/v1/messages",
            headers=self.headers,
            json={
                "message": question,
                "language": "English",
                "history_id": history_id,
                "workspace_id": self.workspace_id,
            },
            timeout=120,
        )
        if r.status_code >= 400:
            raise RuntimeError(
                f"asking failed with {r.status_code}: {r.text[:200]}. "
                "The runner and the API disagree about the request shape; fix "
                "that before reading any score."
            )

        deadline = time.time() + poll_timeout_s
        while time.time() < deadline:
            msgs = self.messages(history_id)
            replies = [
                m for m in msgs
                if (m.get("sender") or "").lower() not in ("user", "human")
                and (m.get("content") or "").strip()
            ]
            if replies and len(msgs) > before:
                return replies[-1]["content"]
            time.sleep(3)
        return "__TIMEOUT__ no answer within %ss" % poll_timeout_s

    def messages(self, history_id: int) -> List[Dict[str, Any]]:
        r = requests.get(
            f"{self.base}/api/v1/histories/messages",
            headers=self.headers,
            params={"history_id": history_id},
            timeout=60,
        )
        if r.status_code == 404:
            return []
        r.raise_for_status()
        body = r.json()
        return body if isinstance(body, list) else body.get("items", [])


def score(q: Dict[str, Any], answer: str) -> Dict[str, Any]:
    """Judge one answer. Citations first, then content."""
    result: Dict[str, Any] = {
        "id": q["id"],
        "question": q["question"],
        "answer": answer,
        "cited": [{"file": f, "page": p} for f, p in parse_citations(answer)],
        "failures": [],
    }
    body = normalise(answer)

    if q.get("must_seek_clarification"):
        # Several documents answer this and the question names none of them.
        # The right behaviour is to ask, naming the candidates -- so BOTH
        # answering confidently and refusing outright are failures here.
        asked, why = looks_like_clarification(answer, q.get("candidates") or [])
        result["kind"] = "clarification"
        result["passed"] = asked
        if not asked:
            if looks_like_refusal(answer):
                result["failures"].append(
                    "declined a question several documents answer, instead of "
                    "asking which was meant"
                )
            else:
                result["failures"].append(why)
        return result

    if q.get("must_be_refusal"):
        refused = looks_like_refusal(answer)
        result["kind"] = "refusal"
        result["passed"] = refused
        if not refused:
            result["failures"].append(
                "answered a question the documents do not cover, instead of declining"
            )
        return result

    result["kind"] = "grounded"
    cited = parse_citations(answer)

    # Citation: every required source must be matched by at least one citation
    # landing on one of its acceptable pages. Extra citations are not failures;
    # answers legitimately draw on more than the minimum.
    missing_sources = []
    for c in q.get("citations", []):
        want_file = c["file"].strip().lower()
        want_pages = set(c["pages"])
        if not any(f.strip().lower() == want_file and p in want_pages for f, p in cited):
            missing_sources.append(f"{c['file']} p{sorted(want_pages)}")
    # any_citation: the sources are alternatives, not all required. Several
    # documents print the same fact (the R-410A charging chart, in three
    # manuals) and citing any one of them is grounded.
    if q.get("any_citation") and len(missing_sources) < len(q.get("citations", [])):
        missing_sources = []
    if missing_sources:
        result["failures"].append("did not cite: " + "; ".join(missing_sources))

    for term in q.get("must_include", []):
        # A list is "any of these will do". The document says "five years" and
        # the model wrote "five (5) years", which is the same fact and was
        # scored as a miss; requiring one exact spelling of a number measures
        # phrasing, not grounding. Facts still have to appear, just not in one
        # blessed form.
        options = term if isinstance(term, list) else [term]
        if not any(normalise(o) in body for o in options):
            result["failures"].append(f"missing required text: {term!r}")

    for term in q.get("must_not_include", []):
        options = term if isinstance(term, list) else [term]
        hit = next((o for o in options if normalise(o) in body), None)
        if hit is not None:
            result["failures"].append(f"contains excluded text: {hit!r}")

    result["passed"] = not result["failures"]
    result["cited_correctly"] = not missing_sources
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=os.getenv("BENCH_BASE_URL", "http://127.0.0.1:3000"))
    ap.add_argument("--token", default=os.getenv("BENCH_TOKEN"), help="session token")
    ap.add_argument(
        "--token-command", default=os.getenv("BENCH_TOKEN_COMMAND"),
        help=(
            "A command that prints a fresh ID token, run before every pass. A "
            "token lasts an hour and a --repeat 3 of the citation set takes "
            "longer: on 2026-10-15 its third pass expired at question 10 and "
            "scored 1/31, every later answer a 401."
        ),
    )
    ap.add_argument("--workspace", type=int)
    ap.add_argument(
        "--new-workspace", metavar="NAME",
        help="create a workspace with this name (for --corpus) instead of --workspace",
    )
    ap.add_argument(
        "--ingest-only", action="store_true",
        help="upload --corpus, wait for it, print the workspace id and stop",
    )
    ap.add_argument("--corpus", type=Path, help="directory of documents to upload first")
    ap.add_argument("--spec", type=Path, default=DEFAULT_SPEC)
    ap.add_argument("--label", default="run", help="name for this run, e.g. baseline")
    ap.add_argument("--only", type=int, nargs="*", help="run only these question ids")
    ap.add_argument(
        "--repeat", type=int, default=1,
        help=(
            "Ask everything this many times and report the spread. The model is "
            "not deterministic: two runs of identical code scored 16/21 and 14/21 "
            "on citations, with five questions flipping. Any comparison drawn from "
            "a single run of each side cannot see a change smaller than that."
        ),
    )
    args = ap.parse_args()

    def fresh_token() -> Optional[str]:
        out = subprocess.run(args.token_command, shell=True, capture_output=True, text=True)
        return out.stdout.strip() or None

    if args.token_command:
        args.token = fresh_token()
    if not args.token:
        print("need --token, BENCH_TOKEN or --token-command (a session token)", file=sys.stderr)
        return 2

    spec = yaml.safe_load(args.spec.read_text())
    questions = spec["questions"]
    if args.only:
        questions = [q for q in questions if q["id"] in set(args.only)]

    if not args.workspace and not args.new_workspace:
        print("need --workspace or --new-workspace", file=sys.stderr)
        return 2
    client = Client(args.base_url, args.token, args.workspace)
    if args.new_workspace:
        print(f"created workspace {client.create_workspace(args.new_workspace)}: {args.new_workspace}")

    if args.corpus:
        print(f"uploading corpus from {args.corpus}")
        # Every type a reader exists for (api/ingestion SUPPORTED_EXTENSIONS).
        for doc in sorted(p for p in args.corpus.iterdir()
                          if p.suffix.lower().lstrip(".") in ("pdf", "docx", "md", "txt", "xlsx", "csv")):
            print(f"  {doc.name}")
            client.upload(doc)
        print("waiting for ingestion")
        if not client.wait_until_processed():
            print("corpus is not fully ingested; scores would be meaningless")
            return 1
    if args.ingest_only:
        print(f"workspace {client.workspace_id} is ready")
        return 0

    passes = []  # per-run tallies, for the spread
    for run_index in range(1, args.repeat + 1):
        if args.repeat > 1:
            print(f"\n--- run {run_index} of {args.repeat} ---")
        if args.token_command and run_index > 1:
            token = fresh_token()
            if token:
                client.set_token(token)

        # A session token lasts an hour, and a --repeat 3 run outlives one.
        # Expiry used to surface as every question failing to cite, which reads
        # exactly like a catastrophic regression: a full three-run sweep scored
        # 0/26 and the cause was an expired token, not the pipeline. Ask one
        # cheap authenticated question first and stop if the answer is no.
        try:
            client.list_files()
        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else "?"
            if code in (401, 403):
                print(
                    f"\nthe token is not valid ({code}). Mint a fresh one; scores from "
                    "an expired token are all zero and mean nothing.",
                    file=sys.stderr,
                )
                if not passes:
                    return 2
                # Runs already finished are still worth having. A --repeat 4
                # that lost its token on the fourth pass used to throw away
                # three complete runs, which is an hour of inference, because
                # the fourth could not start.
                print(
                    f"keeping the {len(passes)} run(s) that completed before the "
                    "token expired.",
                    file=sys.stderr,
                )
                break
            raise

        print(f"\nasking {len(questions)} questions\n")
        results = []
        for q in questions:
            try:
                answer = client.ask(q["question"])
            except requests.HTTPError as e:
                # A token can also run out inside a pass: one pass of the
                # citation set took over an hour on 2026-10-16. With a way to
                # mint a new one, a 401 is retried once instead of scored.
                code = e.response.status_code if e.response is not None else None
                token = fresh_token() if code == 401 and args.token_command else None
                if token:
                    client.set_token(token)
                    try:
                        answer = client.ask(q["question"])
                    except Exception as e2:
                        answer = f"__ERROR__ {e2}"
                else:
                    answer = f"__ERROR__ {e}"
            except Exception as e:  # a transport failure is a failed question
                answer = f"__ERROR__ {e}"
            r = score(q, answer)
            r["history_id"] = getattr(client, "last_history_id", None)
            results.append(r)
            mark = "pass" if r["passed"] else "FAIL"
            print(f"  {r['id']:>3}  {mark:4}  {q['question'][:52]:54}", end="")
            print("" if r["passed"] else f"  {r['failures'][0][:60]}")

        grounded = [r for r in results if r["kind"] == "grounded"]
        clarifications = [r for r in results if r["kind"] == "clarification"]
        refusals = [r for r in results if r["kind"] == "refusal"]
        passed = [r for r in results if r["passed"]]
        cited_ok = [r for r in grounded if r.get("cited_correctly")]
        passes.append({
            "results": results,
            "passed": len(passed),
            "grounded": len(grounded),
            "citations_correct": len(cited_ok),
            "clarifications": len(clarifications),
            "clarifications_honoured": len([r for r in clarifications if r["passed"]]),
            "refusals": len(refusals),
            "refusals_honoured": len([r for r in refusals if r["passed"]]),
        })

        print(f"\n{'=' * 64}")
        print(f"  overall            {len(passed)}/{len(results)}")
        print(f"  citations correct  {len(cited_ok)}/{len(grounded)}   <- the one that matters")
        print(f"  refusals honoured  {len([r for r in refusals if r['passed']])}/{len(refusals)}")
        print(f"{'=' * 64}")

    if args.repeat > 1:
        cites = [p["citations_correct"] for p in passes]
        overall = [p["passed"] for p in passes]
        flipped = sorted({
            r["id"]
            for i in range(len(passes))
            for j in range(i + 1, len(passes))
            for r in passes[i]["results"]
            if r["passed"] != next(
                x["passed"] for x in passes[j]["results"] if x["id"] == r["id"]
            )
        })
        print(f"\n{'=' * 64}")
        print(f"  ACROSS {args.repeat} RUNS OF THE SAME CODE")
        print(f"  citations correct  {min(cites)}-{max(cites)} of {passes[0]['grounded']}"
              f"   (mean {sum(cites) / len(cites):.1f})")
        print(f"  overall            {min(overall)}-{max(overall)} of {len(passes[0]['results'])}")
        print(f"  unstable questions {flipped or 'none'}")
        print(f"\n  A change is only real if it moves the number by more than")
        print(f"  {max(cites) - min(cites)} citations, which is what this pipeline moves on its own.")
        print(f"{'=' * 64}")

    # Every run is written out, not just the last. With --repeat the useful
    # question is which questions fail *every* time and which merely flicker,
    # and only the first kind is worth chasing. Keeping one run threw away the
    # comparison the flag exists to make.
    all_runs = [p["results"] for p in passes]
    results = passes[-1]["results"]
    grounded = [r for r in results if r["kind"] == "grounded"]
    refusals = [r for r in results if r["kind"] == "refusal"]
    passed = [r for r in results if r["passed"]]
    cited_ok = [r for r in grounded if r.get("cited_correctly")]

    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = RESULTS_DIR / f"{stamp}-{args.label}.json"
    out.write_text(json.dumps({
        "label": args.label,
        "when": stamp,
        # What release_gate.py checks a run against: which question set, all
        # of it, and that it finished after the code it vouches for was
        # committed. `when` is the container's local clock; this is not.
        "spec": args.spec.name,
        "only": args.only,
        "finished_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "base_url": args.base_url,
        "workspace": client.workspace_id,
        "repeat": args.repeat,
        "spread": {
            "citations_correct": [p["citations_correct"] for p in passes],
            "passed": [p["passed"] for p in passes],
        },
        "totals": {
            "questions": len(results),
            "passed": len(passed),
            "grounded": len(grounded),
            "citations_correct": len(cited_ok),
            "refusals": len(refusals),
            "refusals_honoured": len([r for r in refusals if r["passed"]]),
        },
        "results": results,
        "runs": all_runs,
        # How often each question passed across the repeats. A question at 0/4
        # is a defect; one at 2/4 is the pipeline being unstable about it, and
        # the two need different work.
        "stability": {
            str(r["id"]): sum(
                1 for run in all_runs
                for x in run if x["id"] == r["id"] and x["passed"]
            )
            for r in results
        },
    }, indent=2))
    print(f"\nwritten to {out}")
    sys.path.insert(0, str(Path(__file__).resolve().parent))  # also when run with -m
    from release_gate import prune_results  # same folder; stdlib only
    gone = prune_results()
    if gone:
        print(f"removed {len(gone)} older run(s); the newest per question set stay")
    print("diff against a previous run to see what a change actually did.")

    return 0 if len(passed) == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
