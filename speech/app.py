"""Syntext's speech service: turns recordings into text with timestamps.

The worker's media reader (api/ingestion/media.py) calls it. It is its own
container so the main image stays small and CPU-only: only this one carries
Whisper and the CUDA libraries, and only this one asks for the GPU. Without
Docker, api/desktop.py runs it as one more program.

    GET  /health                       {"ok": true, "device": "cuda"|"cpu", ...}
    POST /probe      {"path"}          {"duration": seconds}
    POST /transcribe {"path", "start", "end", "language"?}
         -> {"language", "segments": [{"start", "end", "text"}]}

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
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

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
_audio_cache: Dict[str, Any] = {}  # {"key": (path, mtime), "audio": ndarray}


def _cuda_available() -> bool:
    # SPEECH_DEVICE=cpu: a computer with an NVIDIA card but not the CUDA
    # libraries counts a card here and then fails on the first recording.
    if os.getenv("SPEECH_DEVICE") == "cpu":
        return False
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def _load():
    global _model, _device
    if _model is None:
        from faster_whisper import WhisperModel
        _device = "cuda" if _cuda_available() else "cpu"
        started = time.time()
        _model = WhisperModel(MODEL_NAME, device=_device, compute_type="int8")
        log.info("loaded %s on %s in %.1fs", MODEL_NAME, _device, time.time() - started)
    return _model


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
    if os.name == "nt":     # as api/core/storage_backends.py stored it
        object_path = re.sub(r'[<>:"|?*\\\x00-\x1f]', "_", object_path)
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
        with _lock:
            if _model is not None and _last_used and time.time() - _last_used > IDLE_UNLOAD_S:
                _model = None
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
    return {"ok": True, "model": MODEL_NAME, "device": _device or ("cuda" if _cuda_available() else "cpu"),
            "loaded": _model is not None}


@app.post("/probe")
def probe(req: Probe) -> Dict[str, Any]:
    path = _resolve(req.path)
    with _lock:
        try:
            audio = _audio(path)
        except Exception as e:
            raise HTTPException(status_code=422, detail=f"could not read the recording: {e}")
    return {"duration": round(len(audio) / SAMPLE_RATE, 2)}


@app.post("/transcribe")
def transcribe(req: Window) -> Dict[str, Any]:
    global _last_used
    path = _resolve(req.path)
    with _lock:
        try:
            audio = _audio(path)
        except Exception as e:
            raise HTTPException(status_code=422, detail=f"could not read the recording: {e}")
        try:
            model = _load()
        except Exception as e:
            log.exception("the speech model could not be loaded")
            raise HTTPException(status_code=503, detail=f"no speech model: {e}")
        _wait_to_cool()
        first = int(max(0.0, req.start) * SAMPLE_RATE)
        last = len(audio) if req.end is None else min(len(audio), int(req.end * SAMPLE_RATE))
        window = audio[first:last]
        started = time.time()
        segments: List[Dict[str, Any]] = []
        language = req.language
        if len(window) >= SAMPLE_RATE // 2:
            pieces, info = model.transcribe(window, language=req.language, vad_filter=True, beam_size=5)
            for s in pieces:
                text = s.text.strip()
                if text:
                    segments.append({"start": round(req.start + s.start, 2),
                                     "end": round(req.start + s.end, 2), "text": text})
            language = info.language
        _last_used = time.time()
        log.info("%s %.0f-%.0fs: %d segments in %.1fs (%s)", path.name, req.start,
                 req.start + len(window) / SAMPLE_RATE, len(segments), time.time() - started, language)
    return {"language": language, "segments": segments}
