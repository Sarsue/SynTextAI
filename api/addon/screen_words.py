"""The words on a video's slides and tables, in another language: addon.media.translate_screen.

Each picture that holds still is read once, by the reader documents are read with, and its
words are changed the way a PDF's diagrams are (picture_words.py). What changed is cut out
as pieces for addon.media.make, which lays each only over what it replaces.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


@dataclass
class Screen:
    wide: int = 0
    high: int = 0
    pieces: List[Dict[str, Any]] = field(default_factory=list)      # for addon.media.make
    stills: List[Dict[str, Any]] = field(default_factory=list)      # {"at", "done": [[was, is]], "left": [[was, means]]}
    corner: List[int] = field(default_factory=list)                 # the emptiest: [left or right, top or bottom] as 0 or 1
    over: Optional[float] = None                                    # words after this second were not read


async def translate(look, into, folder: Path, route: str, told) -> Screen:
    """look: what addon.media.look found in the video, its pictures in folder."""
    from PIL import Image

    screen = Screen(look.get("wide", 0), look.get("high", 0))
    stills = look["stills"]
    if look.get("over"):
        screen.over = stills[-1]["end"]
    seen: List[Tuple[Any, List[Dict[str, Any]]]] = []
    for n, still in enumerate(stills):
        path = folder / still["file"]
        picture = np.array(Image.open(path).convert("RGB")).astype("int16")
        screen.corner = screen.corner or _quiet_corner(picture)
        # From the last still picture to the next one. In between something moves, and a
        # piece shows only where what it replaces is still there, so it cannot be wrong.
        start = stills[n - 1]["end"] - 0.6 if n else 0.0
        end = stills[n + 1]["start"] + 0.6 if n + 1 < len(stills) else look["seconds"] + 1
        # The same slide again, or the speaker's face again: read once.
        pieces = next((k[1] for k in seen if k[0].shape == picture.shape and _alike(k[0], picture)), None)
        if pieces is None:
            made = await into.picture(path.read_bytes(), route)
            new = np.array(Image.open(io.BytesIO(made.png)).convert("RGB")) if made.done else None
            pieces = _pieces(picture, new, folder, f"piece-{n:04d}") if made.done else []
            seen.append((picture, pieces))
            if made.done or made.left:
                screen.stills.append({"at": still["start"], "done": made.done, "left": made.left})
        screen.pieces += [{**piece, "start": start, "end": end} for piece in pieces]
        path.unlink(missing_ok=True)
        if told:
            await told((n + 1) / len(stills))
    return screen


def _quiet_corner(picture) -> List[int]:
    """The corner with the least in it, for a small note: [left or right, top or bottom] as 0 or 1.
    The bottom holds subtitles in the middle only."""
    high, wide = picture.shape[0] // 8, picture.shape[1] // 4
    busy = {(x, y): float(np.abs(np.diff(part.mean(axis=2), axis=1)).mean()) for x, y, part in (
        (1, 0, picture[:high, -wide:]), (0, 0, picture[:high, :wide]), (0, 1, picture[-high:, :wide]), (1, 1, picture[-high:, -wide:]))}
    return list(min(busy, key=busy.get))


def _alike(a, b) -> bool:
    off = np.abs(a - b).max(axis=2)
    return float((off > 40).mean()) < 0.0015


def _pieces(old, new, folder: Path, name: str) -> List[Dict[str, Any]]:
    """Where the two pictures differ, cut out: what to lay there, and what must still be under it."""
    import cv2
    from PIL import Image

    changed = (np.abs(old - new.astype("int16")).max(axis=2) > 0).astype("uint8")
    reach = max(3, old.shape[0] // 90)
    count, _, places, _ = cv2.connectedComponentsWithStats(cv2.dilate(changed, np.ones((reach, 2 * reach + 1), "uint8")))
    out = []
    for n in range(1, count):
        x, y, wide, high, _ = (int(v) for v in places[n])
        patch = new[y:y + high, x:x + wide].copy()
        # A small video file leaves a faint shadow round every letter. Where the slide is one
        # flat colour the shadow goes with the letters it belonged to.
        ground = np.median(patch.reshape(-1, 3), axis=0)
        near = np.abs(patch.astype("int16") - ground).max(axis=2) < 26
        if near.mean() > 0.55 and patch[near].std(axis=0).max() < 6:
            patch[near] = ground.astype("uint8")
        Image.fromarray(patch).save(folder / f"{name}-{n}.png")
        Image.fromarray(old[y:y + high, x:x + wide].astype("uint8")).save(folder / f"{name}-{n}-over.png")
        out.append({"file": f"{name}-{n}.png", "over": f"{name}-{n}-over.png", "x": x, "y": y})
    return out
