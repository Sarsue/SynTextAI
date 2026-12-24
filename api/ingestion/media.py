"""Audio and video, read as what was said and when.

THE READER

The speech service (speech/app.py, its own container) turns the recording into
text with timestamps. This reader asks it for the recording in windows of
WINDOW_S seconds, groups what was said by the minute, and stores each minute
as a page:

    page_num    the minute, from 1: page 13 is 12:00 to 13:00.
    text        what was said in that minute.
    flags       {"type": "media", "start_time", "end_time"}: the seconds the
                minute's speech actually starts and ends, so a citation plays
                from the first word rather than the top of the minute.

So search, embedding, resuming and the language step are the ones documents
use, and a citation says "at 12:04" and opens the player there
(answer_composer.py, place_label).

WHY WINDOWS

Each window is stored before the next is transcribed, so an hour-long
recording is searchable as it goes and a restart picks up at the window it
stopped in, as pages do for a long PDF. Between windows the speech service
checks the GPU's temperature.

WHY A PATH, NOT BYTES

The recording is never read into this process. The speech service mounts the
same document volume and reads the file by its object path, so a 2 GB video
costs nothing here. That needs the local storage backend, which every
self-hosted install uses; with S3 storage a recording is refused with a
message saying so.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

import httpx

from api.ingestion.base_processor import FileProcessor

logger = logging.getLogger(__name__)

AUDIO_EXTENSIONS = ("mp3", "m4a", "wav")
VIDEO_EXTENSIONS = ("mp4", "mov", "webm")
MEDIA_EXTENSIONS = AUDIO_EXTENSIONS + VIDEO_EXTENSIONS

WINDOW_S = int(os.getenv("SPEECH_WINDOW_S", "600"))
# A 10-minute window took about a minute on the home server's GPU and about
# five on a CPU; this is room for a slow CPU, not an expected time.
WINDOW_TIMEOUT_S = float(os.getenv("SPEECH_WINDOW_TIMEOUT_S", "1800"))

SPEECH_OFF = (
    "Audio and video need the speech service, which is not running. "
    "Add speech (or speech-gpu) to COMPOSE_PROFILES in .env and start Syntext again."
)
# api/desktop.py starts it by itself, so there is no setting to change.
if os.getenv("SYNTEXT_DESKTOP"):
    SPEECH_OFF = "The part of Syntext that hears recordings is not running. Close Syntext, open it again and try once more."
NO_MODEL = ("The speech model could not be downloaded. It is 1.6 GB and needed once. "
            "Check the internet connection and the free disk space, then try again.")


def speech_url() -> str:
    return os.getenv("SPEECH_URL", "").rstrip("/")


def is_media(filename: str) -> bool:
    return (filename or "").rsplit(".", 1)[-1].lower() in MEDIA_EXTENSIONS if "." in (filename or "") else False


def speech_available(timeout: float = 3.0) -> bool:
    """True when the speech service answers. Checked at upload, so a recording
    is refused with a reason instead of failing later in the worker."""
    url = speech_url()
    if not url:
        return False
    try:
        return httpx.get(f"{url}/health", timeout=timeout).status_code == 200
    except Exception:
        return False


def clock(seconds: float) -> str:
    """12:04, or 1:02:09 past the hour."""
    s = int(max(0, seconds))
    h, rest = divmod(s, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def minute_units(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Group timed segments into one unit per minute, the shape storage takes.

    A segment belongs to the minute it starts in. Minutes with no speech have
    no unit, the way a blank page has no text.
    """
    minutes: Dict[int, List[Dict[str, Any]]] = {}
    for seg in segments:
        text = (seg.get("text") or "").strip()
        if text:
            minutes.setdefault(int(seg["start"] // 60) + 1, []).append(seg)
    units = []
    for minute in sorted(minutes):
        segs = minutes[minute]
        text = " ".join(s["text"].strip() for s in segs)
        units.append({
            "page_num": minute,
            "text": text,
            "page_text": text,
            "flags": {"type": "media", "start_time": float(segs[0]["start"]),
                      "end_time": float(segs[-1]["end"])},
        })
    return units


class MediaProcessor(FileProcessor):
    """Audio (.mp3, .m4a, .wav) and video (.mp4, .mov, .webm)."""

    # The worker skips downloading the file for a reader that reads it from
    # storage itself (workflows/tasks.py).
    reads_from_storage = True

    def __init__(self, store: Any):
        super().__init__()
        self.store = store

    async def process(self, file_data: Optional[bytes], file_id: int, user_id: int,
                      filename: str, file_url: str = "", **kwargs) -> Dict[str, Any]:
        from api.core.storage_backends import LocalStorageBackend, get_backend
        from api.core.utils import object_path_from_url, save_reading

        file_type = filename.rsplit(".", 1)[-1].lower()
        url = speech_url()
        if not url:
            return self._failed(file_id, file_type, SPEECH_OFF)
        if not isinstance(get_backend(), LocalStorageBackend):
            return self._failed(file_id, file_type, "Audio and video need local storage (STORAGE_BACKEND=local)")
        object_path = object_path_from_url(file_url)
        if not object_path:
            return self._failed(file_id, file_type, "This recording has no stored file")

        record = await self.store.file_repo.get_file_by_id(int(file_id)) or {}
        try:
            await self.store.file_repo.update_file_status(int(file_id), "embedding")
        except Exception:
            logger.debug("Non-fatal: could not update status to 'embedding'")

        stored_chunks = 0
        stored_minutes = 0
        resumed = 0
        language: Optional[str] = None
        try:
            async with httpx.AsyncClient(timeout=WINDOW_TIMEOUT_S) as client:
                r = await client.post(f"{url}/probe", json={"path": object_path})
                if r.status_code != 200:
                    return self._failed(file_id, file_type, "This recording could not be read")
                duration = float(r.json()["duration"])
                already = await self.store.file_repo.stored_page_numbers(int(file_id))
                done_through = max(already) if already else 0  # minutes, from 1

                start = 0.0
                while start < duration:
                    end = min(duration, start + WINDOW_S)
                    # Resume: a window whose last minute is already stored was
                    # finished before a restart.
                    if done_through and int(end // 60) <= done_through and end < duration:
                        resumed += 1
                        start = end
                        continue
                    r = await client.post(f"{url}/transcribe", json={
                        "path": object_path, "start": start, "end": end, "language": language,
                    })
                    if r.status_code != 200:
                        logger.error(f"Speech service {r.status_code} on {filename} {start:.0f}s: {r.text[:300]}")
                        return self._failed(file_id, file_type, NO_MODEL if r.status_code == 503 else
                                            "The speech service could not transcribe this recording")
                    body = r.json()
                    # The language heard in the first window holds for the rest,
                    # so a quiet window is not guessed afresh.
                    language = language or body.get("language")
                    # Kept as heard, sentence by sentence: storage below joins
                    # them into minutes, and subtitles need the sentences.
                    if body.get("segments") and record.get("workspace_id"):
                        await save_reading(record, {"language": language, "segments": body["segments"]},
                                           name=f"heard-{int(start):06d}.json.gz")
                    units = minute_units(body.get("segments") or [])
                    if units:
                        result = await self.embed_and_store_pages(
                            units, file_id=int(file_id), user_id=user_id,
                            filename=filename, file_type=file_type,
                        )
                        stored_chunks += result["stored_chunks"]
                        stored_minutes += result["stored_pages"]
                    logger.info(f"{filename}: {clock(end)} of {clock(duration)} transcribed")
                    start = end
        except httpx.HTTPError as e:
            self._log_error(f"Speech service unreachable for {filename}", e)
            return self._failed(file_id, file_type, SPEECH_OFF)

        if stored_chunks == 0 and not already:
            try:
                await self.store.file_repo.update_file_status(int(file_id), "failed")
            except Exception:
                logger.debug("Non-fatal: could not update status to 'failed'")
            return self._failed(file_id, file_type, "No speech was found in this recording")
        return {
            "success": True,
            "file_id": file_id,
            "metadata": {
                "page_count": stored_minutes,
                "chunk_count": stored_chunks,
                "resumed_windows": resumed,
                "duration_s": duration,
                "language_heard": language,
                "processor_type": "media",
            },
        }

    @staticmethod
    def _failed(file_id, file_type: str, error: str) -> Dict[str, Any]:
        return {"success": False, "file_id": file_id, "error": error,
                "metadata": {"processor_type": "media", "file_type": file_type}}
