"""Who is speaking: which words are the same person's, and a man or a woman.

So that a translated recording answers a woman's voice with a woman's voice, and keeps
two people apart. Nothing here knows or keeps who anyone is: a voice becomes numbers,
the numbers are compared within one recording, and only "speaker 1, a woman" comes out.

The same person: a small network turns every stretch of a second and a half into a fingerprint (CAM++ from
3D-Speaker, Apache 2.0, 28 MB), and near fingerprints are one speaker.
A man or a woman: how high the voice is, over all a speaker says. A child counts as a
woman, whose voice is nearer. A person can put either right before the voice is made.
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

log = logging.getLogger("speech")

RATE = 16000
MODEL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
         "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx")
MODEL_SHA = "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b"     # a different file is refused
# Hertz: men speak under it, women over it. Measured 2026-12-28 on one short clip each from
# 980 readings in 14 languages: 94 of 100 women and 89 of 100 men right. A small classifier
# on the fingerprint did worse on every language it had not been trained on.
BETWEEN = 170.0
UNSURE = (150.0, 190.0)         # in here a person is asked to check

_lock = threading.Lock()
_net = None


def _file() -> Path:
    folder = Path(os.getenv("HF_HOME") or Path.home() / ".cache" / "syntext-speech")
    folder.mkdir(parents=True, exist_ok=True)
    return folder / MODEL.rsplit("/", 1)[1]


def _load():
    global _net
    if _net is None:
        import onnxruntime

        path = _file()
        if not path.exists():
            import requests

            fresh, seen = path.with_suffix(".part"), hashlib.sha256()
            with requests.get(MODEL, stream=True, timeout=60) as reply, open(fresh, "wb") as out:
                reply.raise_for_status()
                for piece in reply.iter_content(1024 * 1024):
                    out.write(piece)
                    seen.update(piece)
            if seen.hexdigest() != MODEL_SHA:
                fresh.unlink()
                raise RuntimeError("the model that tells speakers apart is not the file expected")
            os.replace(fresh, path)
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2
        _net = onnxruntime.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
    return _net


# --- Sound into features ------------------------------------------------------------

def _mel(count: int = 80, size: int = 512, low: float = 20.0, high: float = RATE / 2) -> np.ndarray:
    scale = lambda hertz: 1127.0 * np.log(1.0 + hertz / 700.0)
    edges = np.linspace(scale(low), scale(high), count + 2)
    bins = scale(np.arange(size // 2) * RATE / size)
    rise = (bins[None] - edges[:-2, None]) / (edges[1:-1] - edges[:-2])[:, None]
    fall = (edges[2:, None] - bins[None]) / (edges[2:] - edges[1:-1])[:, None]
    return np.maximum(0, np.minimum(rise, fall)).astype("float32")


_MEL = _mel()
_WINDOW = ((0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** 0.85).astype("float32")


def features(sound: np.ndarray) -> np.ndarray:
    """What Kaldi calls fbank: how much of each of 80 pitches, every hundredth of a second."""
    count = 1 + (len(sound) - 400) // 160
    frames = np.lib.stride_tricks.sliding_window_view(sound, 400)[::160][:count].astype("float32").copy()
    frames -= frames.mean(axis=1, keepdims=True)
    frames[:, 1:] -= 0.97 * frames[:, :-1]
    frames[:, 0] *= 0.03
    power = np.abs(np.fft.rfft(frames * _WINDOW, 512))[:, :256] ** 2
    found = np.log(np.maximum(power @ _MEL.T, 1.1920929e-07))
    return (found - found.mean(axis=0)).astype("float32")


def fingerprint(sound: np.ndarray) -> np.ndarray:
    net = _load()
    made = net.run(None, {net.get_inputs()[0].name: features(sound)[None]})[0].reshape(-1)
    return made / max(1e-9, float(np.linalg.norm(made)))


def pitch(sound: np.ndarray) -> np.ndarray:
    """Hertz for every twentieth of a second with a clear note in it."""
    size, step = 1024, 800
    if len(sound) < size:
        return np.zeros(0)
    # As loud as any other: a quiet recording otherwise has no notes, and every woman in it was a man.
    sound = sound * (0.1 / max(1e-6, float(np.sqrt((sound ** 2).mean()))))
    frames = np.lib.stride_tricks.sliding_window_view(sound, size)[::step].astype("float32")
    frames = frames - frames.mean(axis=1, keepdims=True)
    energy = np.sqrt((frames ** 2).mean(axis=1))
    frames = frames[energy > max(0.004, 0.25 * float(np.percentile(energy, 90)))]
    if not len(frames):
        return np.zeros(0)
    spectrum = np.fft.rfft(frames * np.hanning(size), 2 * size)
    alike = np.fft.irfft(np.abs(spectrum) ** 2)[:, :size]
    window = np.fft.irfft(np.abs(np.fft.rfft(np.hanning(size), 2 * size)) ** 2)[:size]
    alike = alike / np.maximum(alike[:, :1], 1e-9) / np.maximum(window / window[0], 0.05)
    first, last = RATE // 400, RATE // 65
    part = alike[:, first:last]
    best = part.argmax(axis=1)
    # The shortest repeat nearly as good as the best one, or a voice is heard an octave low.
    for row, top in enumerate(part.max(axis=1)):
        peaks = np.flatnonzero((part[row, 1:-1] > part[row, :-2]) & (part[row, 1:-1] >= part[row, 2:]) & (part[row, 1:-1] > 0.88 * top)) + 1
        if len(peaks):
            best[row] = peaks[0]
    sure = part.max(axis=1) > 0.5
    return RATE / (first + best[sure])


# --- Words into speakers ----------------------------------------------------------------

LONG, STEP = 1.6, 0.4           # seconds of sound in one fingerprint, and between two
# Set 2026-12-28 on 16 made-up talks between 12 readers of LibriSpeech, then tried on 16
# between 12 others: 1 word in 100 given to the wrong person, and 16 of 16 counts right.
SAME = 0.47                     # groups at least this alike are one person
SWITCH = 0.6                    # how much better another voice must fit before the speaker changes
AT_ONCE = 300                   # fingerprints grouped at a time, so an hour does not take an hour


def _spans(words: Sequence[Dict[str, float]]) -> List[List[float]]:
    out: List[List[float]] = []
    for word in words:
        if out and word["start"] - out[-1][1] < 0.35:
            out[-1][1] = max(out[-1][1], word["end"])
        else:
            out.append([word["start"], word["end"]])
    return out


def windows(sound: np.ndarray, words: Sequence[Dict[str, float]]) -> Tuple[np.ndarray, np.ndarray]:
    """(the middle of each window in seconds, its fingerprint)."""
    middles: List[float] = []
    prints: List[np.ndarray] = []
    for start, end in _spans(words):
        count = max(1, int(np.ceil((end - start - LONG) / STEP)) + 1)
        for n in range(count):
            a = start + (n * STEP if end - start > LONG else (end - start - LONG) / 2)
            a, b = max(a, start - 0.1), min(a + LONG, end + 0.1)
            piece = sound[max(0, int(a * RATE)):int(b * RATE)]
            if len(piece) >= 0.4 * RATE:
                middles.append((a + b) / 2)
                prints.append(fingerprint(piece))
    return np.array(middles), np.array(prints)


def _join(sums: np.ndarray, same: float, most: Optional[int] = None) -> List[List[int]]:
    """Join the two nearest groups until none are near enough. sums: one row each, added up."""
    groups = [[n] for n in range(len(sums))]
    sums = sums.copy()
    unit = sums / np.maximum(np.linalg.norm(sums, axis=1, keepdims=True), 1e-9)
    near = unit @ unit.T
    np.fill_diagonal(near, -2)
    left = len(groups)
    while left > 1:
        a, b = divmod(int(near.argmax()), len(groups))
        if near[a, b] < same and not (most and left > most):
            break
        groups[a] += groups[b]
        groups[b] = []
        sums[a] += sums[b]
        fresh = sums[a] / max(1e-9, float(np.linalg.norm(sums[a])))
        unit[a], unit[b] = fresh, 0
        near[a] = near[:, a] = unit @ fresh
        near[b] = near[:, b] = -2
        near[a, a] = -2
        gone = [n for n, g in enumerate(groups) if not g]
        near[a, gone] = near[gone, a] = -2
        left -= 1
    return [g for g in groups if g]


def _voices(prints: np.ndarray, same: float, most: Optional[int]) -> np.ndarray:
    """One fingerprint for each person heard."""
    sums = np.concatenate([np.array([prints[start:start + AT_ONCE][g].sum(axis=0)
                                     for g in _join(prints[start:start + AT_ONCE], same)])
                           for start in range(0, len(prints), AT_ONCE)])
    voices = np.array([sums[g].sum(axis=0) for g in _join(sums, same, most)])
    size = np.linalg.norm(voices, axis=1)
    # A cough or a moment of two people at once is not a person: two windows' worth or more is.
    keep = size >= min(2.0, size.max())
    voices = voices[keep]
    return voices / np.linalg.norm(voices, axis=1, keepdims=True)


def _follow(words: Sequence[Dict[str, float]], middles: np.ndarray, prints: np.ndarray, voices: np.ndarray, switch: float) -> List[int]:
    """The speaker of each word: the best fit overall, when changing speaker has a price."""
    fits = prints @ voices.T
    score = np.zeros((len(words), len(voices)))
    for n, word in enumerate(words):
        far = np.abs(middles - (word["start"] + word["end"]) / 2)
        weight = np.maximum(0, 1 - far / (LONG / 2))
        if weight.sum() < 1e-6:
            weight = (far == far.min()).astype(float)
        score[n] = weight @ fits / weight.sum() * max(0.15, min(0.8, word["end"] - word["start"])) * 4
    total, back = score[0].copy(), []
    for n in range(1, len(words)):
        # People change over at a pause or a full stop more than in the middle of a phrase.
        price = switch * (0.4 if words[n]["start"] - words[n - 1]["end"] > 0.25 else 1.0)
        best = int(total.argmax())
        stay = total >= total[best] - price
        back.append(np.where(stay, np.arange(len(voices)), best))
        total = np.where(stay, total, total[best] - price) + score[n]
    out = [int(total.argmax())]
    for step in reversed(back):
        out.append(int(step[out[-1]]))
    return out[::-1]


def tell_apart(sound: np.ndarray, words: Sequence[Dict[str, float]], most: Optional[int] = None) -> Dict[str, Any]:
    """{"speakers": [{"speaker", "voice", "hertz", "sure", "seconds"}], "words": [speaker of each]}.

    Speakers are numbered from 1 in the order they are first heard."""
    with _lock:
        middles, prints = windows(sound, words)
    out = _follow(words, middles, prints, _voices(prints, SAME, most), SWITCH) if len(prints) else [0] * len(words)
    # One short word that runs straight on into the next person's sentence is theirs.
    starts = [0] + [n for n in range(1, len(out)) if out[n] != out[n - 1]] + [len(out)]
    for a, b in zip(starts, starts[1:]):
        if b < len(out) and words[b - 1]["end"] - words[a]["start"] < 0.4 and words[b]["start"] - words[b - 1]["end"] < 0.1:
            out[a:b] = [out[b]] * (b - a)
    order = {who: number for number, who in enumerate(dict.fromkeys(out), 1)}
    out = [order[who] for who in out]
    speakers = []
    for who in sorted(set(out)):
        mine = _spans([w for w, o in zip(words, out) if o == who])
        pieces = [sound[int(a * RATE):int(b * RATE)] for a, b in mine]
        notes = np.concatenate([pitch(p) for p in pieces]) if pieces else np.zeros(0)
        hertz = float(np.median(notes)) if len(notes) else 0.0
        speakers.append({"speaker": who, "voice": "woman" if hertz > BETWEEN else "man", "hertz": round(hertz),
                         "sure": bool(notes.size) and not UNSURE[0] < hertz < UNSURE[1],
                         "seconds": round(sum(b - a for a, b in mine), 1)})
    return {"speakers": speakers, "words": out}
