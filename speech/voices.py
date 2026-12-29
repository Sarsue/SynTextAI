"""Say words aloud, in the listener's language, by a man's or a woman's voice.

Supertonic 3 (Supertone, 99M parameters, OpenRAIL-M: free to use, also for work, with
rules against harm, and what it says must be marked as made by a machine). Chosen
2026-12-28 over three others on the home server's processor: it speaks ten of Syntext's
eleven languages with the same ten voices, five times faster than they are heard, in
0.65 GB, and speech to text heard every number right in all ten. Kokoro has no man in
French and no German, Russian, Korean, Dutch or Vietnamese; Qwen3-TTS took 4.5 s for
each second; Chatterbox talked nonsense on one line in five.

It does not speak Chinese. can_say() says so, and nothing pretends otherwise.
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Tuple

log = logging.getLogger("speech")

LANGUAGES = ("ar", "bg", "cs", "da", "de", "el", "en", "es", "et", "fi", "fr", "hi", "hr", "hu", "id", "it", "ja", "ko",
             "lt", "lv", "nl", "pl", "pt", "ro", "ru", "sk", "sl", "sv", "tr", "uk", "vi")
# In the order speakers get them, so two men in one video do not share a voice.
VOICES: Dict[str, List[str]] = {"man": ["M1", "M2", "M3", "M4", "M5"], "woman": ["F1", "F2", "F3", "F4", "F5"]}
RATE = 44100
# Faster than this and people stop following; slower sounds drugged.
SLOWEST, FASTEST = 0.85, 1.35
USUAL = 1.05
STEPS = 8

_lock = threading.Lock()
_engine = None


def can_say(language: str) -> bool:
    return language in LANGUAGES


def _load():
    global _engine
    if _engine is None:
        from supertonic import TTS

        # The model (400 MB) comes from Hugging Face the first time, beside the one that hears.
        kept = Path(os.getenv("HF_HOME") or Path.home() / ".cache" / "syntext-speech") / "supertonic3"
        _engine = TTS(model="supertonic-3", model_dir=kept, auto_download=True,
                      intra_op_num_threads=max(1, min(6, (os.cpu_count() or 2) - 1)))
    return _engine


def unload() -> None:
    global _engine
    with _lock:
        _engine = None


def loaded() -> bool:
    return _engine is not None


def say(text: str, language: str, voice: str, speed: float = USUAL) -> Tuple[Any, int]:
    """(samples from -1 to 1, their rate). Silence at both ends is cut, so timing is ours to give."""
    import numpy as np

    if not can_say(language):
        raise ValueError(f"no voice speaks {language}")
    if voice not in VOICES["man"] + VOICES["woman"]:
        raise ValueError(f"no voice is called {voice}")
    with _lock:
        engine = _load()
        made, _ = engine.synthesize(text, voice_style=engine.get_voice_style(voice_name=voice), total_steps=STEPS,
                                    speed=float(min(FASTEST, max(SLOWEST, speed))), lang=language)
    samples = np.asarray(made, dtype="float32").reshape(-1)
    loud = np.flatnonzero(np.abs(samples) > 0.01)
    if len(loud):
        edge = int(0.03 * RATE)
        samples = samples[max(0, loud[0] - edge):loud[-1] + edge]
    return samples, RATE


def wav(samples, rate: int, wanted: int = 48000) -> bytes:
    """A WAV file, at the rate a video's sound has."""
    import io
    import wave

    import numpy as np

    if rate != wanted:
        import av

        change = av.AudioResampler(format="flt", layout="mono", rate=wanted)
        frame = av.AudioFrame.from_ndarray(samples[None], format="flt", layout="mono")
        frame.sample_rate = rate
        samples = np.concatenate([f.to_ndarray().reshape(-1) for f in [*change.resample(frame), *change.resample(None)]])
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(wanted)
        file.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return out.getvalue()
