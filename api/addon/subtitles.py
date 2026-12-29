"""Subtitles people can read in time, for add-ons.

    shown = addon.subtitles.cut([(start, end, text), ...])
    addon.subtitles.srt(shown)      # for YouTube, players and editors
    addon.subtitles.vtt(shown)      # for a web page

The rules are the ones broadcasters use: two lines at most, 42 letters to a line (20 for
Chinese, Japanese and Korean, whose letters are wide), up a second at least and seven at
most, and a line broken where the sentence breathes.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

LONGEST, SHORTEST = 7.0, 1.0
GAP = 0.04                  # two subtitles never touch, or the second is not noticed


@dataclass
class Shown:
    start: float
    end: float
    lines: List[str]


def _wide(text: str) -> int:
    """Letters, counting a wide one as two."""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


ROOM = 42


def _pieces(text: str) -> List[str]:
    """What must stay together: words, or single letters where there are no spaces."""
    text = re.sub(r"\s+", " ", text).strip()
    # A French "?" keeps the space before it, and stays with its word.
    text = re.sub(r" ([?!:;»%])", "\u00a0\\1", text).replace("« ", "«\u00a0")
    if re.search(r"[\u3040-\u30ff\u3400-\u9fff]", text):
        return re.findall(r"[A-Za-z0-9.,%/-]+|[^\sA-Za-z0-9][，。！？、；：）」』”]*|\s", text)
    return re.findall(r"\S+\s*", text)


def _cost(left: str, right: str) -> float:
    """How bad it is to break between these: less after a comma, more after a small word."""
    end = left.rstrip()[-1:]
    if end in ".!?…。！？":
        return -14
    if end in ",;:，；：、—–":
        return -8
    return 5 if len((left.split() or [""])[-1]) <= 3 and not _wide(left[-1:]) == 2 else 0


def _halve(text: str, most: int = ROOM) -> List[str]:
    """One line if it fits, or two of about the same length."""
    text = text.strip()
    if _wide(text) <= most:
        return [text]
    parts, best = _pieces(text), None
    for n in range(1, len(parts)):
        a, b = "".join(parts[:n]).strip(), "".join(parts[n:]).strip()
        worst = max(_wide(a), _wide(b))
        if worst <= most:
            score = abs(_wide(a) - _wide(b)) * 0.5 + _cost(a, b)
            if best is None or score < best[0]:
                best = (score, [a, b])
    return best[1] if best else []


def _split(text: str, most: int = ROOM) -> List[List[str]]:
    """The text as subtitles of one or two lines."""
    if halves := _halve(text, most):
        return [halves]
    parts, best = _pieces(text), None
    whole = sum(_wide(p) for p in parts)
    screens = max(2, -(-whole // (2 * most - 8)))
    # Cut off the first of so many screens where it breathes, then go on with the rest.
    for n in range(1, len(parts)):
        a, b = "".join(parts[:n]), "".join(parts[n:])
        if not _halve(a, most):
            break
        score = abs(_wide(a) - whole / screens) * 0.6 + _cost(a, b)
        if best is None or score <= best[0]:
            best = (score, a, b)
    if best is None:                                    # one word longer than the screen
        cut = most
        return [[text[:cut]], *_split(text[cut:], most)]
    return [_halve(best[1], most), *_split(best[2], most)]


def cut(said: Sequence[Tuple[float, float, str]], until: Optional[float] = None, room: int = ROOM) -> List[Shown]:
    """Sentences with their seconds, as subtitles. Long ones become several, each for its share of the time."""
    out: List[Shown] = []
    for n, (start, end, text) in enumerate(said):
        if not text.strip():
            continue
        following = said[n + 1][0] if n + 1 < len(said) else (until if until is not None else end + 3)
        screens = _split(text, room)
        letters = [sum(_wide(line) for line in screen) for screen in screens]
        # Time to read: 17 letters a second, borrowed from the silence that follows.
        need = max(SHORTEST * len(screens), sum(letters) / 17)
        end = min(max(end, start + need), max(end, following - GAP))
        at = start
        for screen, count in zip(screens, letters):
            share = (end - start) * count / max(1, sum(letters))
            out.append(Shown(at, min(at + share, at + LONGEST), screen))
            at += share
    for a, b in zip(out, out[1:]):
        a.end = max(a.start + 0.1, min(a.end, b.start - GAP))
    return out


def _clock(seconds: float, mark: str) -> str:
    ms = max(0, round(seconds * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}{mark}{ms % 1000:03d}"


def srt(shown: Sequence[Shown]) -> str:
    return "\n".join(f"{n}\n{_clock(s.start, ',')} --> {_clock(s.end, ',')}\n" + "\n".join(s.lines) + "\n"
                     for n, s in enumerate(shown, 1))


def vtt(shown: Sequence[Shown]) -> str:
    safe = lambda line: line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return "WEBVTT\n\n" + "\n".join(f"{_clock(s.start, '.')} --> {_clock(s.end, '.')}\n" + "\n".join(map(safe, s.lines)) + "\n"
                                    for s in shown)


def font(text: str, size: int):
    """A font that has these letters, Chinese and Korean too: getlength(text), getbbox(text) and
    write(draw, place, text, fill, anchor), for a Pillow drawing."""
    from api.addon.picture_words import _font

    return _font(text, size)


def picture(lines: Sequence[str], wide: int, high: int):
    """(a PNG image with a clear background, its left, its top) for a video of that size."""
    from PIL import Image, ImageDraw

    size = max(14, round(min(high * 0.048, wide * 0.052)))
    while True:
        font_ = font("".join(lines), size)
        across = max(font_.getlength(line) for line in lines)
        if across <= wide * 0.92 or size <= 10:
            break
        size -= 1
    step, side, top = round(size * 1.32), round(size * 0.6), round(size * 0.3)
    image = Image.new("RGBA", (round(across) + 2 * side, step * len(lines) + 2 * top), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, image.width - 1, image.height - 1), radius=round(size * 0.3), fill=(0, 0, 0, 178))
    for n, line in enumerate(lines):
        font_.write(draw, (image.width / 2, top + step * (n + 0.5)), line, (255, 255, 255, 255), "mm")
    return image, (wide - image.width) // 2, high - image.height - round(high * 0.05)
