"""Syntext's speech service: turns recordings into text with timestamps, and text into speech.

The worker's media reader (api/ingestion/media.py) calls it. It is its own
container so the main image stays small and CPU-only: only this one carries
Whisper and the CUDA libraries, and only this one asks for the GPU. Without
Docker, api/desktop.py runs it as one more program.

    GET  /health                       {"ok": true, "device": "cuda"|"cpu", ...}
    POST /probe      {"path"}          {"duration": seconds}
    POST /transcribe {"path", "start", "end", "language"?}
         -> {"language", "segments": [{"start", "end", "text"}]}
    POST /listen     the same, word by word: {"language", "words": [{"start", "end", "text"}]}
    POST /speakers   {"path", "words": [{"start", "end"}], "most"?}          who says each (speakers.py)
    GET  /voices     which languages can be spoken, and by which voices (voices.py)
    POST /say        {"text", "language", "voice", "speed"}                 a WAV, 48,000 samples a second

`path` is an object path under STORAGE_DIR, the same document volume the app
and worker use, mounted read-only here. A recording is never sent over HTTP,
so a 2 GB video costs a file read, not a 2 GB request.

A long recording is asked for in windows (the worker uses 10 minutes), which
is what lets the worker store and show progress as it goes and resume after a
restart. The decoded audio of the last file is kept, so the windows of one
recording decode it once.

Heat: the home server's GPU reached 96 C transcribing back to back (measured
2026-12-10, docs/ENGINEERING_OVERVIEW.md "Speech on the same GPU"). Before each
window, if the card is above SPEECH_MAX_GPU_C, this waits for it to cool.

The graphics card. The GPU container has NVIDIA's libraries. Without Docker they
are fetched (1.1 GB, SPEECH_LIBRARIES_DIR) when the first recording comes to a
computer with an NVIDIA card, and tried in a program of their own, because a card
or driver that does not suit them can end the program that asks. Until that has
worked, and wherever it does not, recordings are heard on the processor.
SPEECH_DEVICE=cpu leaves the card alone.
"""
from __future__ import annotations

import ctypes
import hashlib
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, Field

try:                            # beside this file in the container, in speech/ without Docker
    from speech import speakers, voices
except ImportError:
    import speakers
    import voices

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("speech")

SAMPLE_RATE = 16000
MODEL_NAME = os.getenv("SPEECH_MODEL", "large-v3-turbo")
STORAGE_DIR = Path(os.getenv("STORAGE_DIR", "/data/files")).resolve()
MAX_GPU_C = int(os.getenv("SPEECH_MAX_GPU_C", "90"))
COOL_TO_C = int(os.getenv("SPEECH_COOL_TO_C", "80"))
# Free the GPU's memory for the embedder when nobody has spoken for a while.
IDLE_UNLOAD_S = int(os.getenv("SPEECH_IDLE_UNLOAD_S", "900"))

app = FastAPI(title="Syntext speech")

_lock = threading.Lock()          # one transcription at a time
_model = None
_device = None
_last_used = 0.0
_last_said = 0.0
_audio_cache: Dict[str, Any] = {}  # {"key": (path, mtime), "audio": ndarray}


def _cuda_available() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


# NVIDIA's libraries, from its own packages on PyPI. cuDNN is the exact version of the
# one ctranslate2 is built with (speech/requirements.txt): it refuses
# the rest of itself in any other version. Change the two together.
LIBRARIES_DIR = os.getenv("SPEECH_LIBRARIES_DIR", "")
LIBRARIES = [
    ("https://files.pythonhosted.org/packages/cb/c0/0a517bfe63ccd3b92eb254d264e28fca3c7cab75d07daea315250fb1bf73/"
     "nvidia_cublas_cu12-12.9.2.10-py3-none-manylinux_2_27_x86_64.whl",
     "e4f53a8ca8c5d6e8c492d0d0a3d565ecb59a751b19cfdaa4f6da0ab2104c1702"),
    ("https://files.pythonhosted.org/packages/ba/51/e123d997aa098c61d029f76663dedbfb9bc8dcf8c60cbd6adbe42f76d049/"
     "nvidia_cudnn_cu12-9.10.2.21-py3-none-manylinux_2_27_x86_64.whl",
     "949452be657fa16687d0930933f032835951ef0892b37d2d53824d1a84dc97a8"),
]
_card = {"state": "not needed yet", "why": ""}      # getting ready | ready | not used


def _fetch_libraries() -> Path:
    """The folder with NVIDIA's libraries, filled the first time."""
    done = Path(LIBRARIES_DIR) / "-".join(sha[:8] for _, sha in LIBRARIES)
    if done.is_dir():
        return done
    import requests

    shutil.rmtree(LIBRARIES_DIR, ignore_errors=True)        # older ones, or a fetch cut short
    fresh = Path(LIBRARIES_DIR) / "unfinished"
    fresh.mkdir(parents=True)
    for url, sha in LIBRARIES:
        package, seen = fresh / "package.zip", hashlib.sha256()
        with requests.get(url, stream=True, timeout=60) as reply, open(package, "wb") as out:
            reply.raise_for_status()
            for piece in reply.iter_content(1024 * 1024):
                out.write(piece)
                seen.update(piece)
        if seen.hexdigest() != sha:
            raise RuntimeError(f"{url.rsplit('/', 1)[1]} is not the file expected")
        with zipfile.ZipFile(package) as parts:
            for part in parts.infolist():
                if ".so." in part.filename:
                    with parts.open(part) as source, open(fresh / Path(part.filename).name, "wb") as out:
                        shutil.copyfileobj(source, out, 1024 * 1024)
        package.unlink()
    os.replace(fresh, done)
    return done


def _use_libraries(folder: Path) -> None:
    """Let ctranslate2 find them when it first uses the card."""
    # It uses one already loaded under the name asked for. Some need others first.
    left = sorted(folder.glob("*.so.*"))
    while left:
        waiting = []
        for part in left:
            try:
                ctypes.CDLL(str(part), mode=ctypes.RTLD_GLOBAL)
            except OSError as e:
                waiting.append(part)
                problem = e
        if len(waiting) == len(left):
            raise problem
        left = waiting


def _try_card() -> None:
    """In a program of its own (python -m speech.app try): one second, on the card."""
    if LIBRARIES_DIR:       # what the program above loaded is not passed on
        _use_libraries(_fetch_libraries())
    import numpy
    from faster_whisper import WhisperModel

    model = WhisperModel(MODEL_NAME, device="cuda", compute_type="int8")
    list(model.transcribe(numpy.zeros(SAMPLE_RATE, dtype="float32"), language="en")[0])


def _prepare_card() -> None:
    try:
        folder = _fetch_libraries()
        while _device is None:                  # the model is still being downloaded
            time.sleep(1)
        _use_libraries(folder)
        tried = subprocess.run([sys.executable, "-m", "speech.app", "try"], capture_output=True, text=True,
                               errors="replace", timeout=600, stdin=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if tried.returncode:
            raise RuntimeError((tried.stderr.strip().splitlines() or [f"it ended with {tried.returncode}"])[-1])
        _card["state"] = "ready"
        log.info("the graphics card works; recordings use it from here")
    except Exception as e:
        _card.update(state="not used", why=str(e)[:300])
        log.warning("recordings stay on the processor: %s", e)


def _device_now() -> str:
    if os.getenv("SPEECH_DEVICE") == "cpu" or _card["state"] == "not used":
        return "cpu"
    if not LIBRARIES_DIR:                       # the containers: built with the libraries, or without
        return "cuda" if _cuda_available() else "cpu"
    if _card["state"] == "not needed yet":
        if _cuda_available():
            _card["state"] = "getting ready"
            threading.Thread(target=_prepare_card, daemon=True).start()
        else:
            _card.update(state="not used", why="no NVIDIA card")
    return "cuda" if _card["state"] == "ready" else "cpu"


def _give_up_card(e: Exception) -> None:
    """Until the model is next unloaded: most often other programs have filled the card."""
    _card.update(state="not used", why=str(e)[:300], then=_card["state"])
    log.warning("the graphics card failed, so the processor takes over: %s", e)


def _load():
    global _model, _device
    device = _device_now()
    if _model is None or _device != device:
        from faster_whisper import WhisperModel
        _model = None                           # one at a time in memory
        started = time.time()
        try:
            _model = WhisperModel(MODEL_NAME, device=device, compute_type="int8")
        except Exception as e:
            if device != "cuda":
                raise
            _give_up_card(e)
            device = "cpu"
            _model = WhisperModel(MODEL_NAME, device=device, compute_type="int8")
        _device = device
        log.info("loaded %s on %s in %.1fs", MODEL_NAME, _device, time.time() - started)
    return _model


def _hear(window, language: Optional[str], words: bool = False):
    """(segments, language), on the processor when the card gives up."""
    for last in (False, True):
        try:
            pieces, info = _load().transcribe(window, language=language, vad_filter=True, beam_size=5, word_timestamps=words)
            return list(pieces), info.language
        except Exception as e:
            if last or _device != "cuda":
                raise
            _give_up_card(e)


def _gpu_temp() -> Optional[int]:
    if _device != "cuda":
        return None
    try:
        import pynvml
        pynvml.nvmlInit()
        handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        return int(pynvml.nvmlDeviceGetTemperature(handle, pynvml.NVML_TEMPERATURE_GPU))
    except Exception:
        return None


def _wait_to_cool() -> None:
    temp = _gpu_temp()
    if temp is None or temp < MAX_GPU_C:
        return
    log.info("GPU at %d C; waiting to cool below %d C", temp, COOL_TO_C)
    deadline = time.time() + 300
    while time.time() < deadline:
        time.sleep(10)
        temp = _gpu_temp()
        if temp is None or temp <= COOL_TO_C:
            break
    log.info("GPU at %s C; going on", temp)


def _resolve(object_path: str) -> Path:
    target = (STORAGE_DIR / object_path).resolve()
    if STORAGE_DIR not in target.parents:
        raise HTTPException(status_code=400, detail="path is outside storage")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="no such recording")
    return target


def _audio(path: Path):
    from faster_whisper import decode_audio
    key = (str(path), path.stat().st_mtime)
    if _audio_cache.get("key") != key:
        _audio_cache.clear()
        _audio_cache["audio"] = decode_audio(str(path), sampling_rate=SAMPLE_RATE)
        _audio_cache["key"] = key
    return _audio_cache["audio"]


def _unload_when_idle() -> None:
    global _model, _last_used
    while True:
        time.sleep(60)
        if voices.loaded() and time.time() - _last_said > IDLE_UNLOAD_S:
            voices.unload()
        with _lock:
            if _model is not None and _last_used and time.time() - _last_used > IDLE_UNLOAD_S:
                _model = None
                if "then" in _card:             # worth another try
                    _card.update(state=_card.pop("then"), why="")
                _audio_cache.clear()
                log.info("idle for %ds; model unloaded", IDLE_UNLOAD_S)


threading.Thread(target=_unload_when_idle, daemon=True).start()


class Probe(BaseModel):
    path: str


class Window(BaseModel):
    path: str
    start: float = 0.0
    end: Optional[float] = None
    language: Optional[str] = None


@app.get("/health")
def health() -> Dict[str, Any]:
    return {"ok": True, "model": MODEL_NAME, "device": _device or "not loaded yet",
            "loaded": _model is not None, "card": _card}


@app.post("/probe")
def probe(req: Probe) -> Dict[str, Any]:
    path = _resolve(req.path)
    with _lock:
        try:
            audio = _audio(path)
        except Exception as e:
            raise HTTPException(status_code=422, detail=f"could not read the recording: {e}")
    return {"duration": round(len(audio) / SAMPLE_RATE, 2)}


def inside(pieces, seconds: float) -> List[Tuple[float, float, str]]:
    """(start, end, text) of what was heard while there was sound.

    At the end of a stretch the model sometimes goes on past it: in a lecture cut at 20:00 it
    heard "You", "you" and "you" at 20:05, 20:07 and 20:09 (2026-12-29). There is nothing there
    to hear, so nothing real is lost. Nor in a word of no length in the last tenth. Silence, hiss, hum and music gave no words at all."""
    return [(p.start, min(p.end, seconds), getattr(p, "text", None) or getattr(p, "word", ""))
            for p in pieces if p.start < seconds - 0.1 or min(p.end, seconds) - p.start > 0.05]


def _heard(req: Window, words: bool):
    """(what the model heard, the language, its seconds), for one stretch of a recording."""
    global _last_used
    path = _resolve(req.path)
    with _lock:
        try:
            audio = _audio(path)
        except Exception as e:
            raise HTTPException(status_code=422, detail=f"could not read the recording: {e}")
        try:
            _load()
        except Exception as e:
            log.exception("the speech model could not be loaded")
            raise HTTPException(status_code=503, detail=f"no speech model: {e}")
        _wait_to_cool()
        first = int(max(0.0, req.start) * SAMPLE_RATE)
        last = len(audio) if req.end is None else min(len(audio), int(req.end * SAMPLE_RATE))
        window = audio[first:last]
        started = time.time()
        pieces, language = _hear(window, req.language, words) if len(window) >= SAMPLE_RATE // 2 else ([], req.language)
        _last_used = time.time()
        log.info("%s %.0f-%.0fs: %d segments in %.1fs (%s)", path.name, req.start,
                 req.start + len(window) / SAMPLE_RATE, len(pieces), time.time() - started, language)
    return pieces, language, len(window) / SAMPLE_RATE


@app.post("/transcribe")
def transcribe(req: Window) -> Dict[str, Any]:
    pieces, language, seconds = _heard(req, False)
    return {"language": language, "segments": [
        {"start": round(req.start + start, 2), "end": round(req.start + end, 2), "text": text.strip()}
        for start, end, text in inside(pieces, seconds) if text.strip()]}


@app.post("/listen")
def listen(req: Window) -> Dict[str, Any]:
    pieces, language, seconds = _heard(req, True)
    return {"language": language, "words": [
        {"start": round(req.start + start, 2), "end": round(req.start + end, 2), "text": word}
        for start, end, word in inside([w for s in pieces for w in s.words or []], seconds) if word.strip()]}


class Stretch(BaseModel):
    start: float
    end: float


class Words(BaseModel):
    path: str
    words: List[Stretch] = Field(max_length=100_000)
    most: Optional[int] = Field(None, ge=1, le=20)


@app.post("/speakers")
def who_speaks(req: Words) -> Dict[str, Any]:
    path = _resolve(req.path)
    with _lock:
        try:
            audio = _audio(path)
        except Exception as e:
            raise HTTPException(status_code=422, detail=f"could not read the recording: {e}")
    try:
        return speakers.tell_apart(audio, [w.model_dump() for w in req.words], req.most)
    except Exception as e:
        log.exception("speakers could not be told apart")
        raise HTTPException(status_code=503, detail=f"speakers could not be told apart: {e}")


@app.get("/voices")
def which_voices() -> Dict[str, Any]:
    return {"languages": list(voices.LANGUAGES), **voices.VOICES, "slowest": voices.SLOWEST, "fastest": voices.FASTEST}


class Line(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    language: str
    voice: str
    speed: float = voices.USUAL


@app.post("/say")
def say(req: Line) -> Response:
    global _last_said
    _last_said = time.time()
    try:
        samples, rate = voices.say(req.text, req.language, req.voice, req.speed)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        log.exception("the voice could not speak")
        raise HTTPException(status_code=503, detail=f"no voice: {e}")
    return Response(voices.wav(samples, rate), media_type="audio/wav")


if __name__ == "__main__" and sys.argv[1:] == ["try"]:
    _try_card()
