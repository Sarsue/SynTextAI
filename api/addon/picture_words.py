"""The words in a picture: find them, take them out, write others in their place.

For translating a diagram so it still looks like the diagram (translation.py,
2026-12-28). Nothing here asks a model, and nothing redraws the picture: an
image AI could move a wire or change a number without saying so. Only the
letters change. Every line, arrow and colour around them is the original's.

    labels = find(png, route)             # what is written, and where
    new_png, wrote = write(png, {0: "Pressostat basse pression"}, labels)

A label that cannot be read well, or whose new words do not fit, is left as it
was: write() says which it wrote.
"""
from __future__ import annotations

import io
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

SURE = 0.8              # how sure the reader must be of a line for it to be replaced
SURE_OF_NUMBERS = 0.93  # and of one with a number in it
SMALLEST = 0.62         # new letters may shrink to this much of the old ones, and no further
LEAST_PIXELS = 8        # letters under this height cannot be read by anyone
FLAT = 26               # how far paper may vary in brightness and still count as one colour


@dataclass
class Line:
    box: Tuple[int, int, int, int]      # left, top, right, bottom
    text: str
    sure: float
    turn: int = 0                       # quarter turns clockwise that make it read left to right


@dataclass
class Label:
    """One thing the picture says, on one line or several."""
    lines: List[Line] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(line.text for line in self.lines)

    @property
    def box(self) -> Tuple[int, int, int, int]:
        boxes = [line.box for line in self.lines]
        return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))

    @property
    def readable(self) -> bool:
        return all(l.sure >= (SURE_OF_NUMBERS if re.search(r"\d", l.text) else SURE) for l in self.lines)

    @property
    def turn(self) -> int:
        return self.lines[0].turn


# --- Finding --------------------------------------------------------------------

def find(png: bytes, route: str = "") -> List[Label]:
    """What is written in the picture."""
    from api.ingestion import docling_processor as reading

    # The reader documents are read with, in the document's own script.
    model = reading._specialist_model(route.partition(":")[2]) if route and route != reading.DEFAULT_OCR_ROUTE else None
    reader = reading._rapidocr(model) if model else reading._ocr_engine()
    page = _pixels(png)
    found = reader(page, use_det=True, use_cls=model is None, use_rec=True)
    lines = []
    for box, text, sure in zip(found.boxes if found.boxes is not None else [], found.txts or [], found.scores or []):
        text = (text or "").strip()
        (x0, y0), (x1, y1) = np.min(box, axis=0), np.max(box, axis=0)
        if text and x1 - x0 >= 3 and y1 - y0 >= 3:
            sideways = y1 - y0 > 1.5 * (x1 - x0) and len(text) > 1
            lines.append(Line((max(0, int(x0)), max(0, int(y0)), int(np.ceil(x1)), int(np.ceil(y1))), text, float(sure),
                              turn=1 if sideways else 0))
    if any(line.turn for line in lines):
        _face(page, lines, reading._rapidocr(model))
    return [label for turn in range(4) for label in _together([l for l in lines if l.turn == turn], page, turn)]


def _face(page: np.ndarray, lines: List[Line], reader) -> None:
    """Which way each sideways line faces. The reader turns a line before reading it and does not
    say so. So it reads the line both ways round, and the way it is surer of is right."""
    for line in (each for each in lines if each.turn):
        x0, y0, x1, y1 = line.box
        crop = page[y0:y1, x0:x1]
        sure = []
        for turn in (1, 3):
            got = reader(np.rot90(crop, k=-turn).copy(), use_det=False, use_cls=False, use_rec=True)
            sure.append(float(got.scores[0]) if got.txts else 0.0)
        line.turn = 3 if sure[1] > sure[0] else 1


def _turned(box: Tuple[int, int, int, int], turn: int, wide: int, high: int) -> Tuple[int, int, int, int]:
    """The box after its picture, wide by high, was given that many quarter turns clockwise."""
    x0, y0, x1, y1 = box
    for _ in range(turn % 4):
        x0, y0, x1, y1 = high - y1, x0, high - y0, x1
        wide, high = high, wide
    return x0, y0, x1, y1


# A line that starts something of its own: a numbered step, a bullet, "C = 21"".
_STARTS = re.compile(r"^\W|^[A-Z0-9]{1,3}\s*[=:.)-]")
_WORDS = re.compile(r"[^\W\d_]{2,}")


def _together(lines: List[Line], page: np.ndarray, turn: int) -> List[Label]:
    """Lines that are one label written on several lines. "LOW PRESSURE" over
    "SWITCH" must be translated as one thing; two rows of a list must not."""
    high, wide = page.shape[:2]
    around = [(_turned(line.box, turn, wide, high), line) for line in lines]
    around.sort(key=lambda each: (each[0][1], each[0][0]))
    grey = np.rot90(page, k=-turn).min(axis=2).astype(int)
    groups: List[List[Tuple[Tuple[int, int, int, int], Line]]] = []
    for each in around:
        # With a code or a number before it, a line is a row of a list: "F  Flowrater".
        if not _has_key(each[0], [(b, l.text) for b, l in around], grey):
            home = next((g for g in reversed(groups) if _goes_on(g, each, grey)), None)
            if home:
                home.append(each)
                continue
        groups.append([each])
    return [Label([line for _, line in group]) for group in groups]


def _has_key(box, others, grey: np.ndarray) -> bool:
    x0, y0, x1, y1 = box
    tall = y1 - y0
    if any(len(text) <= 3 and 0 <= x0 - b[2] <= 4 * tall and abs((b[1] + b[3]) - (y0 + y1)) < 0.7 * tall
           for b, text in others):
        return True
    # Dashes or dots leading to it: "HPS ------ HIGH PRESSURE SWITCH".
    before = grey[y0 + tall // 3:max(y0 + tall // 3 + 1, y1 - tall // 3), max(0, x0 - 2 * tall):max(0, x0 - 1)]
    if not before.size:
        return False
    marks = (before < np.median(grey[y0:y1, x0:x1]) - 2 * FLAT).any(axis=0)
    return int(marks.sum()) > 0.35 * tall


def _goes_on(group, each, grey: np.ndarray) -> bool:
    (box, line), (above, last) = each, group[-1]
    tall, was = box[3] - box[1], above[3] - above[1]
    gap = box[1] - above[3]
    # Boxes sit loosely around letters, so lines of one label overlap a little.
    if not (-0.45 * was <= gap <= 0.35 * was and 0.75 <= tall / was <= 1.33):
        return False
    left, middle = abs(box[0] - above[0]), abs(sum(box[::2]) - sum(above[::2])) / 2
    if min(left, middle) > 0.8 * was:
        return False
    if last.text.rstrip()[-1:] in ".:;!?" or _STARTS.match(line.text):
        return False
    if not _WORDS.search(last.text) or len(line.text) < 2:
        return False
    # "in between" goes on to "5 to 10 sec"; "5 kW" does not go on to "10 kW".
    if line.text[0].isdigit() and (last.text[0].isdigit() or not re.search(r"[a-z]{2,}$", last.text)):
        return False
    # A rule between them: a heading over its list, or two rows of a table.
    a, c = max(box[0], above[0]), min(box[2], above[2])
    b, d = above[3] - int(0.3 * was), box[1] + int(0.3 * tall)
    if c > a and d > b:
        band = grey[b:d, a:c]
        if ((band < np.median(grey[above[1]:box[3], a:c]) - FLAT).mean(axis=1) > 0.95).any():
            return False
    # Had the next word fitted on the line above, someone chose to start a new line there.
    first = line.text.split()[0]
    needs = (above[2] - above[0]) + (box[2] - box[0]) * (len(first) + 1) / max(1, len(line.text))
    return needs > 0.97 * max([box[2] - box[0]] + [b[2] - b[0] for b, _ in group])


# --- Writing --------------------------------------------------------------------

def write(png: bytes, words: Dict[int, str], labels: List[Label]) -> Tuple[bytes, List[int]]:
    """The picture with labels[n] saying words[n], and which n it could write."""
    from PIL import Image

    page = _pixels(png)
    taken = np.zeros(page.shape[:2], np.int32)      # whose words are where, so two labels never overlap
    for n, label in enumerate(labels, 1):
        for x0, y0, x1, y1 in (line.box for line in label.lines):
            taken[y0:y1, x0:x1] = n
    # How heavy the letters are, against our plain (0) and bold (1). A blurred scan makes
    # every letter look heavy, so a label is bold only when it stands out on its page.
    heavy = {n: _weight(page, labels[n]) for n in words}
    usual = float(np.median(list(heavy.values()))) if heavy else 0.0
    wrote = [n for n, text in words.items()
             if _replace(page, taken, labels[n], n + 1, text, heavy[n] > max(0.7, min(usual, 0.9) + 0.3)
                         or (len(heavy) < 4 and heavy[n] > 0.8))]
    out = io.BytesIO()
    Image.fromarray(page).save(out, format="PNG", optimize=True)
    return out.getvalue(), wrote


def _replace(page: np.ndarray, taken: np.ndarray, label: Label, number: int, text: str, bold: bool) -> bool:
    """Works on the label and the paper around it, turned so the words run left to right."""
    where, area, boxes = _cut_out(page, label)
    a, b, c, d = where
    others = (taken[b:d, a:c] != number) & (taken[b:d, a:c] > 0)
    others = np.rot90(others, k=-label.turn).copy()
    paper, ink, flat = _colours(area, boxes)
    if not flat:
        return False                            # over a photo: covering it would show
    letters = _letters(area, boxes, paper)
    if not letters.any():
        return False
    size, _ = _looks_like(_dark(area, letters, paper, ink), boxes, [line.text for line in label.lines])
    grown = _grow(letters)
    area[grown] = paper
    busy = _grow((np.abs(area.astype(int) - paper.astype(int)).max(axis=2) > FLAT)) | others
    place = _place(text, boxes, busy, size, bold)
    if place is None:
        return False
    drawn = _draw(area, place, ink)
    page[b:d, a:c] = np.rot90(area, k=label.turn)
    taken[b:d, a:c][np.rot90(drawn, k=label.turn)] = number
    return True


def _cut_out(page: np.ndarray, label: Label):
    """The label and the paper around it: (where, a copy, the lines' boxes in it)."""
    x0, y0, x1, y1 = label.box
    tall = float(np.median([min(l.box[2] - l.box[0], l.box[3] - l.box[1]) for l in label.lines]))
    around = int(1.2 * max(x1 - x0, y1 - y0) + 5 * tall)
    a, b = max(0, x0 - around), max(0, y0 - around)
    c, d = min(page.shape[1], x1 + around), min(page.shape[0], y1 + around)
    boxes = [_turned((l.box[0] - a, l.box[1] - b, l.box[2] - a, l.box[3] - b), label.turn, c - a, d - b) for l in label.lines]
    area = np.rot90(page[b:d, a:c], k=-label.turn).copy()
    return (a, b, c, d), area, boxes


def _dark(area: np.ndarray, letters: np.ndarray, paper: np.ndarray, ink: np.ndarray) -> np.ndarray:
    """The letters without their soft edges: past half way from the paper to the ink."""
    off = np.abs(area.astype(int) - paper.astype(int)).max(axis=2)
    return letters & (off > 0.5 * np.abs(ink.astype(int) - paper.astype(int)).max())


def _weight(page: np.ndarray, label: Label) -> float:
    _, area, boxes = _cut_out(page, label)
    paper, ink, _ = _colours(area, boxes)
    letters = _letters(area, boxes, paper)
    return _looks_like(_dark(area, letters, paper, ink), boxes, [line.text for line in label.lines])[1]


def _grow(marks: np.ndarray) -> np.ndarray:
    import cv2

    return cv2.dilate(marks.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)


def _colours(area: np.ndarray, boxes) -> Tuple[np.ndarray, np.ndarray, bool]:
    """The paper's colour, the letters' colour, and whether the paper is one colour."""
    inside = np.concatenate([area[y0:y1, x0:x1].reshape(-1, 3) for x0, y0, x1, y1 in boxes]).astype(int)
    # The commonest colour in the box is the paper: letters cover a third of it at most.
    keys, counts = np.unique(inside // 16, axis=0, return_counts=True)
    paper = np.median(inside[(inside // 16 == keys[counts.argmax()]).all(axis=1)], axis=0)
    off = np.abs(inside - paper).max(axis=1)
    strong = inside[off > max(60.0, 0.6 * float(off.max()))]
    ink = np.median(strong, axis=0) if len(strong) else np.zeros(3)
    return paper.astype(np.uint8), ink.astype(np.uint8), float((off < FLAT).mean()) > 0.45


def _letters(area: np.ndarray, boxes, paper: np.ndarray) -> np.ndarray:
    """Which pixels are the label's letters. What runs on past the box is a wire,
    a border or an arrow, not a letter, and stays."""
    import cv2

    ink = (np.abs(area.astype(int) - paper.astype(int)).max(axis=2) > FLAT).astype(np.uint8)
    marks = np.zeros(ink.shape, bool)
    for x0, y0, x1, y1 in boxes:
        tall = y1 - y0
        pad = tall
        a, b, c, d = max(0, x0 - pad), max(0, y0 - pad), min(ink.shape[1], x1 + pad), min(ink.shape[0], y1 + pad)
        count, parts, stats, _ = cv2.connectedComponentsWithStats(ink[b:d, a:c], connectivity=8)
        inner = np.zeros(parts.shape, bool)
        inner[y0 - b:y1 - b, x0 - a:x1 - a] = True
        within = np.bincount(parts[inner], minlength=count)
        for n in range(1, count):
            left, top, wide, high, size = stats[n]
            whole = left + a >= x0 - 2 and top + b >= y0 - 2 and left + wide + a <= x1 + 2 and top + high + b <= y1 + 2
            # The reader's box can cut the first or last letter in two.
            cut = wide <= 1.3 * tall and high <= 1.2 * tall and within[n] >= 0.4 * size
            if whole or cut:
                marks[b:d, a:c] |= parts == n
            elif within[n]:
                marks[b:d, a:c] |= _touching((parts == n).astype(np.uint8), inner, tall)
    return marks


def _touching(part: np.ndarray, inner: np.ndarray, tall: int) -> np.ndarray:
    """The letters in a mark where a letter touches a line: what is left without the line."""
    import cv2

    lines = cv2.HoughLinesP(part, 1, np.pi / 360, threshold=int(1.2 * tall), minLineLength=1.6 * tall, maxLineGap=2)
    rest = part.copy()
    for x0, y0, x1, y1 in (np.reshape(lines, (-1, 4)) if lines is not None else []):
        cv2.line(rest, (int(x0), int(y0)), (int(x1), int(y1)), 0, 3)
    letters = np.zeros(part.shape, bool)
    if lines is None:
        return letters
    count, parts, stats, middles = cv2.connectedComponentsWithStats(rest, connectivity=8)
    for n in range(1, count):
        _, _, wide, high, size = stats[n]
        x, y = (int(v) for v in middles[n])
        if inner[y, x] and size >= 0.04 * tall * tall and wide <= 1.3 * tall and 0.3 * tall <= high <= 1.2 * tall:
            letters |= parts == n
    return letters


def _looks_like(letters: np.ndarray, boxes, texts: List[str]) -> Tuple[float, float]:
    """(size, weight): what makes our font match the letters that were there.
    A weight of 0 is our plain letters, 1 our bold ones."""
    sizes, weights = [], []
    for (x0, y0, x1, y1), text in zip(boxes, texts):
        reach = max(2, (y1 - y0) // 6)
        part = letters[max(0, y0 - reach):y1 + reach, max(0, x0 - reach):x1 + reach]
        rows, columns = np.flatnonzero(part.any(axis=1)), np.flatnonzero(part.any(axis=0))
        if not len(rows):
            continue
        high, wide = rows[-1] - rows[0] + 1, columns[-1] - columns[0] + 1
        font = _font(text, 100)
        l, t, r, b = font.getbbox(text)
        size = min(100 * high / max(1, b - t), 1.12 * 100 * wide / max(1, r - l))
        sizes.append(size)
        covered = part.sum() / max(1, high * wide)
        plain, thick = _covers(text, False), _covers(text, True)
        weights.append((covered - plain) / max(0.01, thick - plain))
    if not sizes:
        return float(min(b[3] - b[1] for b in boxes)), 0.0
    return float(np.median(sizes)), float(np.median(weights))


def _covers(text: str, bold: bool) -> float:
    """How much of its own box a line of our letters covers."""
    from PIL import Image, ImageDraw

    font = _font(text, 40, bold)
    l, t, r, b = font.getbbox(text)
    sheet = Image.new("L", (max(1, round(r - l)), max(1, round(b - t))), 0)
    font.write(ImageDraw.Draw(sheet), (-l, -t), text, 255)
    return float((np.asarray(sheet) > 127).mean())


@dataclass
class _Place:
    rows: List[Tuple[float, float, str]]        # left, baseline, words
    font: Any


def _place(text: str, boxes, busy: np.ndarray, size: float, bold: bool) -> Optional[_Place]:
    """Where the new words go: as big as the old ones if they can be, on empty paper only."""
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    own, middle = x1 - x0, (y0 + y1) / 2
    tall = float(np.median([b[3] - b[1] for b in boxes]))
    before, after = _free(busy, x0, y0, x1, y1, tall)
    side = _side(boxes, before, after, tall)
    most = own + min(before, 1.2 * own + 4 * tall) + min(after, 1.2 * own + 4 * tall)
    widths = (own * 1.03, own + (most - own) * 0.35, own + (most - own) * 0.7, most, own * 0.8, own * 0.62)
    # The rows it had, a little smaller if need be, before more rows; and only then smaller still.
    for more, least in ((0, 0.85), (2, SMALLEST)):
        held = size
        while held >= max(LEAST_PIXELS, least * size) - 0.01:
            font = _font(text, max(1, round(held)), bold)
            up, down = -font.getbbox("H", anchor="ls")[1], max(1, font.getbbox("p", anchor="ls")[3])
            step = max(held * 1.16, up + down + 1)
            layouts = {tuple(rows): None for rows in (_wrap(text, font, width) for width in widths)
                       if rows and len(rows) <= len(boxes) + more}
            for rows in sorted(layouts, key=len):
                high = up + step * (len(rows) - 1)
                for slip in (0, -0.3, 0.3, -0.6, 0.6, -1.0, 1.0):
                    top = middle - high / 2 + slip * tall
                    for lean in ((0,) if side == "middle" else (0, 0.25, -0.25)):
                        made = []
                        for n, row in enumerate(rows):
                            wide = font.getlength(row)
                            at = {"left": x0, "right": x1 - wide, "middle": (x0 + x1 - wide) / 2}[side] + lean * tall
                            made.append((at, top + up + n * step, row))
                        if _clear(busy, made, font, up, down):
                            return _Place(made, font)
            held -= max(0.5, held * 0.05)
    return None


def _clear(busy: np.ndarray, rows, font, up: float, down: float) -> bool:
    """Empty paper under every row, and no line between two of them."""
    spans = [(at, base, at + font.getlength(row)) for at, base, row in rows]
    if not all(_empty(busy, a, base - up, c, base + down * 0.7) for a, base, c in spans):
        return False
    return all(_empty(busy, max(a, e), base, max(max(a, e) + 1, min(c, g)), below - up)
               for (a, base, c), (e, below, g) in zip(spans, spans[1:]))


def _empty(busy: np.ndarray, x0: float, y0: float, x1: float, y1: float) -> bool:
    a, b, c, d = int(x0) - 1, int(y0) - 1, int(np.ceil(x1)) + 1, int(np.ceil(y1)) + 1
    if a < 0 or b < 0 or c > busy.shape[1] or d > busy.shape[0]:
        return False
    return not busy[b:d, a:c].any()


def _free(busy: np.ndarray, x0: int, y0: int, x1: int, y1: int, tall: float) -> Tuple[int, int]:
    """Empty paper to the left and right of the label, along its middle."""
    inset = int(0.2 * (y1 - y0))
    band = busy[max(0, y0 + inset):max(y0 + inset + 1, y1 - inset)].any(axis=0)
    left, right = np.flatnonzero(band[:x0]), np.flatnonzero(band[x1:])
    return x0 - int(left[-1]) - 1 if len(left) else x0, int(right[0]) if len(right) else len(band) - x1


def _side(boxes, before: int, after: int, tall: float) -> str:
    """Which edge a label keeps: the one it was lined up on, or was next to."""
    if len(boxes) > 1:
        spread = {"left": np.ptp([b[0] for b in boxes]), "right": np.ptp([b[2] for b in boxes]),
                  "middle": np.ptp([(b[0] + b[2]) / 2 for b in boxes])}
        best = min(spread, key=spread.get)
        if spread["left"] <= 0.35 * tall:
            return "left"
        return best
    if abs(before - after) <= 0.35 * (before + after) and max(before, after) < 6 * tall:
        return "middle"                         # in a box of its own
    return "right" if after < tall and before > 2 * after else "left"


def _wrap(text: str, font, width: float) -> Optional[List[str]]:
    joined = bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff]", text))         # no spaces to break at
    parts, between = (list(text), "") if joined else (re.sub(r" ([?!:;])", "\u00a0\\1", text).split(" "), " ")
    rows, row = [], ""
    for part in parts:
        longer = f"{row}{between}{part}" if row else part
        if font.getlength(longer) <= width:
            row = longer
        elif font.getlength(part) > width:
            return None
        else:
            rows.append(row)
            row = part
    return rows + [row] if row else rows


def _draw(area: np.ndarray, place: _Place, ink: np.ndarray) -> np.ndarray:
    """Write it, and say which pixels are now taken."""
    from PIL import Image, ImageDraw

    sheet, taken = Image.fromarray(area), np.zeros(area.shape[:2], bool)
    draw = ImageDraw.Draw(sheet)
    for at, base, row in place.rows:
        place.font.write(draw, (at, base), row, tuple(int(v) for v in ink), "ls")
        l, t, r, b = place.font.getbbox(row, anchor="ls")
        l, t, r, b = at + l, base + t, at + r, base + b
        taken[max(0, int(t)):int(b) + 1, max(0, int(l)):int(r) + 1] = True
    area[:] = np.asarray(sheet)
    return taken


# --- Letters --------------------------------------------------------------------

def _pixels(png: bytes) -> np.ndarray:
    from PIL import Image

    return np.array(Image.open(io.BytesIO(png)).convert("RGB"))


@lru_cache(maxsize=8)
def _font_file(name: str) -> str:
    for folder in filter(None, (os.getenv("SYNTEXT_FONTS"), "/usr/share/fonts")):
        found = next(iter(sorted(Path(folder).rglob(name))), None)
        if found:
            return str(found)
    raise RuntimeError(f"The font {name} is not installed")


@lru_cache(maxsize=512)
def _sized(name: str, size: int):
    from PIL import ImageFont

    return ImageFont.truetype(_font_file(name), size)


_WIDE = r"\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef"


class Letters:
    """A font, with another for the letters it does not have.

    The Chinese one has no numbers, no Latin letters and no bullet: "450" came out as three
    empty boxes (2026-12-28). Measured and written run by run; one font alone is left to Pillow."""

    def __init__(self, name: str, size: int, spare: str = ""):
        self.main, self.spare = _sized(name, size), _sized(spare, size) if spare else None

    def _runs(self, text: str):
        for run in re.findall(f"[{_WIDE}]+|[^{_WIDE}]+", text):
            yield (self.main if re.match(f"[{_WIDE}]", run) else self.spare), run

    def getlength(self, text: str) -> float:
        return sum(font.getlength(run) for font, run in self._runs(text)) if self.spare else self.main.getlength(text)

    def _rise(self, anchor: str) -> float:
        """From where the anchor is down to the line the letters stand on."""
        up, down = self.main.getmetrics()
        return {"a": up, "s": 0, "m": (up - down) / 2}[anchor[1]]

    def getbbox(self, text: str, anchor: str = "la"):
        if not self.spare:
            return self.main.getbbox(text, anchor=anchor)
        at, boxes = -self.getlength(text) / 2 if anchor[0] == "m" else 0.0, []
        for font, run in self._runs(text):
            l, t, r, b = font.getbbox(run, anchor="ls")
            boxes.append((at + l, t, at + r, b))
            at += font.getlength(run)
        rise = self._rise(anchor)
        return (min(b[0] for b in boxes), min(b[1] for b in boxes) + rise, max(b[2] for b in boxes), max(b[3] for b in boxes) + rise) if boxes else (0, 0, 0, 0)

    def write(self, draw, place, text: str, fill, anchor: str = "la") -> None:
        if not self.spare:
            draw.text(place, text, font=self.main, fill=fill, anchor=anchor)
            return
        at = place[0] - (self.getlength(text) / 2 if anchor[0] == "m" else 0)
        for font, run in self._runs(text):
            draw.text((at, place[1] + self._rise(anchor)), run, font=font, fill=fill, anchor="ls")
            at += font.getlength(run)


@lru_cache(maxsize=512)
def _type(name: str, size: int, spare: str = "") -> Letters:
    return Letters(name, size, spare)


def _font(text: str, size: int, bold: bool = False) -> Letters:
    if re.search(r"[\uac00-\ud7a3]", text):
        return _type("NanumGothicBold.ttf" if bold else "NanumGothic.ttf", size)
    if re.search(r"[\u3040-\u30ff\u3400-\u9fff\uff00-\uffef]", text):
        return _type("DroidSansFallbackFull.ttf", size, "NotoSans-Bold.ttf" if bold else "NotoSans-Regular.ttf")
    return _type("NotoSans-Bold.ttf" if bold else "NotoSans-Regular.ttf", size)
