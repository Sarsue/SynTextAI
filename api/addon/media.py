"""Recordings and videos, for add-ons: who said what and when, a voice, a new video.

    heard = await addon.media.listen(job, file_id)          # sentences, with seconds and speakers
    sound = await addon.media.say(job, "Bonjour", "fr", voice="woman")
    looks = await addon.media.look(job, file_id, folder)    # the pictures that hold still, to read
    await addon.media.make(job, file_id, into, ...)         # a new video from it

Added 2026-12-28 for Translate a video (api/builtin/translate_video.py). Hearing and
speaking are the speech service's (speech/app.py), so the recording never leaves this
server. Reading and writing video is a program of its own (film.py), stopped with the run.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import httpx
from fastapi import HTTPException, status

from api.addon import screen_words
from api.addon.context import Context
from api.addon.documents import _file
from api.addon.jobs import Job
from api.core.storage_backends import get_backend
from api.core.utils import object_path_from_url
from api.ingestion.media import MEDIA_EXTENSIONS, SPEECH_OFF, VIDEO_EXTENSIONS, WINDOW_S, WINDOW_TIMEOUT_S, speech_url

# What people must be told when a machine speaks: show it, in the language of the voice.
NOTE = {
    "English": "Voice made by AI",
    "Français": "Voix créée par une IA",
    "Español": "Voz creada por IA",
    "Português": "Voz criada por IA",
    "Deutsch": "Stimme von KI erzeugt",
    "Italiano": "Voce creata dall’IA",
    "Nederlands": "Stem gemaakt door AI",
    "Русский": "Голос создан ИИ",
    "Tiếng Việt": "Giọng nói do AI tạo",
    "中文（简体）": "语音由 AI 生成",
    "한국어": "AI가 만든 음성",
}
# The voices, in speech/voices.py. Asked of the service, kept here once known.
_voices: Dict[str, Any] = {}


@dataclass
class Sentence:
    start: float
    end: float
    text: str
    speaker: int = 1


@dataclass
class Speaker:
    number: int
    voice: str                  # "man" or "woman": which kind of voice answers best
    seconds: float
    sure: bool = True           # False: the voice is between the two, so ask a person


@dataclass
class Heard:
    language: str               # its code, as "en"
    seconds: float
    sentences: List[Sentence] = field(default_factory=list)
    speakers: List[Speaker] = field(default_factory=list)


def _refuse(detail: str, code: int = status.HTTP_422_UNPROCESSABLE_ENTITY) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


async def _recording(ctx: Context, file_id: int) -> Tuple[Dict[str, Any], str]:
    record = await _file(ctx, file_id)
    kind = (record["file_name"] or "").rsplit(".", 1)[-1].lower()
    path = object_path_from_url(record.get("file_url") or "")
    if kind not in MEDIA_EXTENSIONS or not path:
        raise _refuse("That document is not a recording or a video.")
    return record, path


async def on_disk(ctx: Context, file_id: int) -> Path:
    """The recording's own file. Only read it."""
    _, path = await _recording(ctx, file_id)
    found = get_backend().local_path(path)
    if not found:
        raise _refuse("Videos need Syntext's files on its own disk (STORAGE_BACKEND=local).")
    return Path(found)


def is_video(name: str) -> bool:
    return (name or "").rsplit(".", 1)[-1].lower() in VIDEO_EXTENSIONS


async def _speech(call: str, body: Dict[str, Any], timeout: float = WINDOW_TIMEOUT_S) -> httpx.Response:
    if not speech_url():
        raise _refuse(SPEECH_OFF)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10)) as web:
            reply = await web.post(f"{speech_url()}/{call}", json=body)
    except httpx.HTTPError:
        raise _refuse(SPEECH_OFF, status.HTTP_503_SERVICE_UNAVAILABLE)
    if reply.status_code == 404 and "Not Found" in reply.text:
        raise _refuse("The speech service is an older one that has no voices. Update it with the rest of Syntext.")
    if reply.status_code != 200:
        try:
            detail = str(reply.json().get("detail"))
        except ValueError:
            detail = reply.text[:200]
        raise _refuse(f"The speech service could not do that: {detail}",
                      status.HTTP_503_SERVICE_UNAVAILABLE if reply.status_code >= 500 else status.HTTP_422_UNPROCESSABLE_ENTITY)
    return reply


# --- Hearing -------------------------------------------------------------------------

LONGEST = 14.0              # seconds in one sentence: more, and it is cut at a comma or a breath
PAUSE = 0.9                 # a silence this long ends a sentence, whatever the punctuation
_ENDS = re.compile(r"[.!?…。！？]['\"”’»)\]]*$")
_BREATHS = re.compile(r"[,;:，；：、—–-]['\"”’»)]*$")


def sentences(words: Sequence[Dict[str, Any]]) -> List[Sentence]:
    """Words with their seconds, and their speaker if known, put together as people say them."""
    out: List[Sentence] = []
    now: List[Dict[str, Any]] = []

    def close(count: Optional[int] = None) -> None:
        nonlocal now
        done, now = now[:count], (now[count:] if count else [])
        text = "".join(w["text"] for w in done).strip()
        if text:
            out.append(Sentence(round(done[0]["start"], 2), round(done[-1]["end"], 2), re.sub(r"\s+", " ", text), done[0].get("speaker", 1)))

    for word in words:
        if now and (word["start"] - now[-1]["end"] > PAUSE or word.get("speaker") != now[-1].get("speaker")):
            close()
        now.append(word)
        if _ENDS.search(word["text"].strip()) and not re.search(r"\b(?:Mr|Mrs|Ms|Dr|St|No|vs|e\.g|i\.e|[A-Z])\.$", word["text"].strip()):
            close()
        elif now[-1]["end"] - now[0]["start"] > LONGEST:
            # The last comma past the first third, or the longest silence between two words.
            third = len(now) // 3
            commas = [n + 1 for n, w in enumerate(now[:-1]) if n >= third and _BREATHS.search(w["text"].strip())]
            gaps = max(range(max(1, third), len(now)), key=lambda n: now[n]["start"] - now[n - 1]["end"]) if len(now) > 2 else None
            close(commas[-1] if commas else gaps)
    close()
    return out


async def listen(job: Job, file_id: int, *, most_speakers: Optional[int] = None,
                 told: Optional[Callable[[float], Any]] = None) -> Heard:
    """What is said in a recording, sentence by sentence, and by which speaker."""
    _, path = await _recording(job, file_id)
    seconds = float((await _speech("probe", {"path": path})).json()["duration"])
    words: List[Dict[str, Any]] = []
    language: Optional[str] = None
    start = 0.0
    while start < seconds:
        await job.check_stopped()
        end = min(seconds, start + WINDOW_S)
        part = (await _speech("listen", {"path": path, "start": start, "end": end, "language": language})).json()
        language = language or part.get("language")
        words += part["words"]
        start = end
        if told:
            await told(start / max(seconds, 0.1))
    if not words:
        raise _refuse("No speech was found in that recording.")
    apart = (await _speech("speakers", {"path": path, "most": most_speakers,
                                        "words": [{"start": w["start"], "end": w["end"]} for w in words]})).json()
    for word, who in zip(words, apart["words"]):
        word["speaker"] = who
    return Heard(language or "en", seconds, sentences(words), [Speaker(s["speaker"], s["voice"], s["seconds"], s.get("sure", True)) for s in apart["speakers"]])


# --- Speaking --------------------------------------------------------------------------

async def voices() -> Dict[str, Any]:
    """{"languages": [codes], "man": [names], "woman": [names], "slowest", "fastest"}"""
    if not _voices:
        if not speech_url():
            raise _refuse(SPEECH_OFF)
        try:
            async with httpx.AsyncClient(timeout=10) as web:
                reply = await web.get(f"{speech_url()}/voices")
        except httpx.HTTPError:
            raise _refuse(SPEECH_OFF, status.HTTP_503_SERVICE_UNAVAILABLE)
        if reply.status_code != 200:
            raise _refuse("The speech service is an older one that has no voices. Update it with the rest of Syntext.")
        _voices.update(reply.json())
    return _voices


async def say(job: Job, text: str, language: str, *, voice: str = "woman", speed: float = 1.05):
    """(samples from -1 to 1, how many a second). voice is "man", "woman", or a voice's own name.

    What it says is made by a machine, and whoever hears it must be told so."""
    from scipy.io import wavfile

    await job.check_stopped()
    known = await voices()
    if language not in known["languages"]:
        raise _refuse("No voice speaks that language yet.")
    name = known[voice][0] if voice in ("man", "woman") else voice
    reply = await _speech("say", {"text": text, "language": language, "voice": name, "speed": speed}, timeout=300)
    rate, samples = wavfile.read(io.BytesIO(reply.content))
    return samples.astype("float32") / 32768.0, rate


def write_voice(into: Path, lines: Sequence[Tuple[float, Any]], seconds: float) -> None:
    """One WAV for make, from what say gave: [(the second it starts, its samples)]. Every voice as loud as the next."""
    import numpy as np
    from scipy.io import wavfile

    whole = np.zeros(int(max([seconds, *(at + len(sound) / 48000 for at, sound in lines)]) * 48000) + 48000, "float32")
    for at, sound in lines:
        heard = sound[np.abs(sound) > 0.01]
        loud = float(np.sqrt((heard ** 2).mean())) if len(heard) else 1.0
        whole[int(at * 48000):int(at * 48000) + len(sound)] += sound * (0.1 / loud)
    whole = whole[:int(max([seconds, *(at + len(sound) / 48000 for at, sound in lines)]) * 48000)]
    wavfile.write(into, 48000, (np.clip(whole, -1, 1) * 32767).astype("int16"))


# --- Pictures ------------------------------------------------------------------------------

async def look(job: Job, file_id: int, folder: Path) -> Dict[str, Any]:
    """{"seconds", "picture", "wide", "high", "stills": [{"file", "start", "end"}], "over"}: the pictures
    of a video that hold still long enough to read, as PNG files in folder."""
    return await _film(job, ["look", str(await on_disk(job, file_id)), str(folder)])


async def translate_screen(job: Job, into, file_id: int, folder: Path, *, language: str = "",
                           told: Optional[Callable[[float], Any]] = None) -> screen_words.Screen:
    """The words on a video's slides and tables, by a Translator, as pieces for make.
    language is the code of the one spoken in it, which says which letters to expect."""
    from api.addon.translation import reader_for

    return await screen_words.translate(await look(job, file_id, folder), into, folder, reader_for(language) if language else "", told)


async def make(job: Job, file_id: int, into: Path, folder: Path, *, pieces: Sequence[Dict[str, Any]] = (),
               voice: Optional[Path] = None, quiet: Sequence[Tuple[float, float]] = (), labels: Optional[Dict[str, str]] = None,
               told: Optional[Callable[[float], Any]] = None) -> None:
    """A new MP4 from a video, without touching it.

    pieces   {"file", "x", "y", "start", "end"} PNGs in folder, laid over the picture. With
             "over", the PNG of what was there, a piece shows only while that is still there
    voice    a WAV of 48,000 samples a second, over the video's own sound, which is turned
             down in quiet, a list of (start, end) in seconds"""
    plan = folder / "plan.json"
    plan.write_text(json.dumps({"video": str(await on_disk(job, file_id)), "into": str(into), "folder": str(folder),
                                "pieces": list(pieces), "voice": str(voice) if voice else None,
                                "quiet": [list(q) for q in quiet], "labels": labels or {}}), "utf-8")
    await _film(job, ["make", str(plan)], told)


async def _film(job: Job, words: List[str], told: Optional[Callable[[float], Any]] = None) -> Dict[str, Any]:
    program = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "api.addon.film", *words, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=4 * 1024 * 1024,
        preexec_fn=(lambda: os.nice(10)) if hasattr(os, "nice") else None)
    found: Dict[str, Any] = {}
    trouble = asyncio.ensure_future(program.stderr.read())
    try:
        while True:
            try:
                line = await asyncio.wait_for(program.stdout.readline(), 3)
            except asyncio.TimeoutError:
                await job.check_stopped()
                continue
            if not line:
                break
            said = json.loads(line)
            if "found" in said:
                found = said["found"]
            elif told:
                await told(said["share"])
        if await program.wait():
            last = (await trouble).decode("utf-8", "replace").strip().splitlines()[-1:]
            raise RuntimeError(f"film.py: {last[0] if last else program.returncode}")
        return found
    finally:
        if program.returncode is None:
            program.kill()
            await program.wait()
        trouble.cancel()
