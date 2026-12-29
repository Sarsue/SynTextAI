"""Look at a video, and make a new one from it, in a program of its own.

    python -m api.addon.film look <video> <folder>      the still moments worth reading
    python -m api.addon.film make <plan.json>           a new video: pictures laid over it, a new sound

Reading and writing video takes a processor for minutes, so it never runs inside the
worker that customers' answers and uploads run in: media.py starts this, and stops it
when its run is stopped. Frames go through one at a time, so an hour needs no more
memory than a minute.

Nothing here knows about languages. Words on a slide arrive as small pictures with the
place and the seconds they belong to, and with what was there before: a piece is laid
only over a frame that still shows what it replaces. So a hand passing over the slide
passes over the new words too, and they go the moment the slide does.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import numpy as np

LOOK_EVERY = 0.5            # seconds between looks for a new picture
GRID = (18, 32)             # the picture in blocks, down and across, for noticing change
CHANGED = 9.0               # how much a block's brightness moves when it shows something new
SAME_PLACE = 16.0           # a frame differs less than this from the picture a piece replaces
MOST_STILLS = 400
SOUND = 48_000


def _upright(frame) -> np.ndarray:
    """The frame as it is meant to be seen: a phone notes that it was held sideways."""
    picture = frame.to_ndarray(format="rgb24")
    turn = int(round((getattr(frame, "rotation", 0) or 0) / 90)) % 4
    return np.ascontiguousarray(np.rot90(picture, k=turn)) if turn else picture


def _frames(film) -> Iterator[Tuple[float, Any]]:
    stream = film.streams.video[0]
    stream.thread_type = "AUTO"
    first = None
    for frame in film.decode(stream):
        if frame.pts is None:
            continue
        at = float(frame.pts * stream.time_base)
        first = at if first is None else first
        yield at - first, frame


def _has_picture(film) -> bool:
    # A song's cover is a video stream of one picture.
    return any(not (s.disposition & s.disposition.attached_pic) for s in film.streams.video) if film.streams.video else False


def about(path: str) -> Dict[str, Any]:
    import av

    with av.open(path) as film:
        found: Dict[str, Any] = {"seconds": float(film.duration or 0) / av.time_base, "picture": _has_picture(film),
                                 "sound": bool(film.streams.audio)}
        if found["picture"]:
            _, frame = next(_frames(film))
            high, wide = _upright(frame).shape[:2]
            found.update(wide=wide, high=high, rate=float(film.streams.video[0].average_rate or 25))
    return found


# --- Looking --------------------------------------------------------------------------

def look(path: str, folder: str) -> Dict[str, Any]:
    """Every picture that holds still long enough to read, as PNG files, with its seconds.

    A slide whose points appear one by one is a new picture each time. A speaker moving
    in one corner is not: blocks that never rest are left out of the comparing."""
    import av
    from PIL import Image

    found = about(path)
    if not found["picture"]:
        return {**found, "stills": []}
    small: List[np.ndarray] = []
    times: List[float] = []
    with av.open(path) as film:
        due = 0.0
        for at, frame in _frames(film):
            if at + 1e-6 < due:
                continue
            due = at + LOOK_EVERY
            grey = frame.to_ndarray(format="gray") if frame.format.name.startswith("yuv") else _upright(frame).mean(axis=2)
            small.append(_blocks(grey))
            times.append(at)
    blocks = np.array(small)
    moments = _still(blocks, times)
    moments, over = moments[:MOST_STILLS], len(moments[MOST_STILLS:])
    stills = []
    with av.open(path) as film:
        waiting = iter(moments)
        now = next(waiting, None)
        for at, frame in _frames(film):
            if now is None:
                break
            if at >= now["show"] - 1e-6:
                name = f"still-{len(stills):04d}.png"
                Image.fromarray(_upright(frame)).save(Path(folder, name))
                stills.append({"file": name, "start": now["start"], "end": now["end"]})
                now = next(waiting, None)
    return {**found, "stills": stills, "over": over}


def _blocks(grey: np.ndarray) -> np.ndarray:
    """Four numbers a block: its brightness, how uneven it is, and each half against the other.
    A line of small letters barely moves the brightness and doubles the unevenness."""
    high, wide = grey.shape[0] // GRID[0] * GRID[0], grey.shape[1] // GRID[1] * GRID[1]
    cut = grey[:high, :wide].astype("float32").reshape(GRID[0], high // GRID[0], GRID[1], wide // GRID[1]).transpose(0, 2, 1, 3)
    flat = cut.reshape(*GRID, -1)
    half = cut.shape[3] // 2
    return np.stack([flat.mean(-1), flat.std(-1), cut[..., :half].mean((-1, -2)) - cut[..., half:].mean((-1, -2))], axis=-1)


def _still(blocks: np.ndarray, times: List[float]) -> List[Dict[str, float]]:
    """The stretches in which the picture, but for its restless parts, stays the same."""
    if not len(times):
        return []
    moved = np.abs(np.diff(blocks, axis=0)).max(axis=-1) > CHANGED if len(times) > 1 else np.zeros((0, *GRID), bool)
    # Restless: moving in more than a third of the looks over twenty seconds around.
    around = int(10 / LOOK_EVERY)
    share = np.array([moved[max(0, n - around):n + around + 1].mean(axis=0) for n in range(len(moved))]) if len(moved) else moved
    calm = share <= 0.34 if len(moved) else moved
    out: List[Dict[str, float]] = []
    start = 0
    end = times[-1] + LOOK_EVERY
    for n in range(1, len(times) + 1):
        if n < len(times):
            against = np.abs(blocks[n] - blocks[start]).max(axis=-1) > CHANGED
            if not (against & calm[n - 1]).any():
                continue
        length = n - start
        if length >= 2 or len(times) == 1:
            stop = times[n] if n < len(times) else end
            # A little after it appeared, when a fade is over.
            out.append({"start": times[start], "end": stop, "show": times[start + min(length - 1, 1 + (length > 4))]})
        start = n
    return out


# --- Making -----------------------------------------------------------------------------

class _Piece:
    """A small picture laid over the video from one second to another."""

    def __init__(self, given: Dict[str, Any], folder: Path):
        from PIL import Image

        self.start, self.end = float(given["start"]), float(given["end"])
        self.x, self.y = int(given["x"]), int(given["y"])
        picture = np.array(Image.open(folder / given["file"]).convert("RGBA"))
        self.colour, self.share = picture[..., :3].astype("float32"), picture[..., 3:].astype("float32") / 255
        self.over = np.array(Image.open(folder / given["over"]).convert("RGB")).astype("int16") if given.get("over") else None

    def lay(self, page: np.ndarray) -> None:
        high, wide = self.colour.shape[:2]
        place = page[self.y:self.y + high, self.x:self.x + wide]
        if place.shape[:2] != (high, wide):
            return
        if self.over is not None:
            # The middle of the differences: noise of a small file is let by, a hand is not.
            off = np.abs(place.astype("int16") - self.over).max(axis=2)
            if off.mean() > SAME_PLACE or (off > 60).mean() > 0.06:
                return
        place[:] = (place * (1 - self.share) + self.colour * self.share).astype("uint8")


def make(plan: Dict[str, Any], say=lambda share: None) -> Dict[str, Any]:
    """plan: {"video", "into", "pieces": [...], "voice": wav or None, "quiet": [[start, end]], "folder", "labels"}"""
    import av

    folder, fresh = Path(plan["folder"]), Path(plan["into"] + ".part.mp4")
    if not about(plan["video"])["picture"]:                 # a recording: only its sound is new
        found = about(plan["video"])
        with av.open(str(fresh), "w", options={"movflags": "+faststart"}) as out:
            for name, value in (plan.get("labels") or {}).items():
                out.metadata[name] = value
            _write_sound(out, out.add_stream("aac", rate=SOUND, layout="stereo"), _sound(plan, found) if plan.get("voice") else _hear(plan["video"]))
        fresh.replace(plan["into"])
        return {"seconds": found["seconds"], "copied": False}
    pieces = sorted((_Piece(p, folder) for p in plan.get("pieces") or []), key=lambda p: p.start)
    found = about(plan["video"])
    sound = _sound(plan, found) if plan.get("voice") else None
    with av.open(plan["video"]) as film, av.open(str(fresh), "w", options={"movflags": "+faststart"}) as out:
        for name, value in (plan.get("labels") or {}).items():
            out.metadata[name] = value
        first = film.streams.video[0]
        copied = not pieces and first.codec_context.name == "h264"
        if copied:
            picture = out.add_stream_from_template(first)
        else:
            rate = first.average_rate or 25
            picture = out.add_stream("libx264", rate=rate, options={"crf": "20", "preset": "veryfast"})
            # Even numbers, which the format asks for.
            picture.width, picture.height, picture.pix_fmt = found["wide"] // 2 * 2, found["high"] // 2 * 2, "yuv420p"
            picture.codec_context.time_base = first.time_base
        kept = None
        if sound is not None:
            heard = out.add_stream("aac", rate=SOUND, layout="stereo")
        elif film.streams.audio:
            source = film.streams.audio[0]
            kept = out.add_stream_from_template(source) if source.codec_context.name == "aac" else out.add_stream("aac", rate=SOUND, layout="stereo")
        if copied:
            _copy(film, first, out, picture)
        else:
            _draw(film, first, out, picture, pieces, found, say)
        if sound is not None:
            _write_sound(out, heard, sound)
        elif kept is not None:
            with av.open(plan["video"]) as again:
                source = again.streams.audio[0]
                if source.codec_context.name == "aac":
                    _copy(again, source, out, kept)
                else:
                    _write_sound(out, kept, _hear(plan["video"]))
    fresh.replace(plan["into"])
    return {"seconds": found["seconds"], "copied": copied}


def _copy(film, stream, out, into) -> None:
    for packet in film.demux(stream):
        if packet.dts is not None:
            packet.stream = into
            out.mux(packet)


def _draw(film, first, out, picture, pieces: List[_Piece], found: Dict[str, Any], say) -> None:
    import av

    wide, high = picture.width, picture.height
    told, last = 0.0, -1
    for at, frame in _frames(film):
        on = [p for p in pieces if p.start <= at < p.end]
        turned = (getattr(frame, "rotation", 0) or 0) % 360
        if on or turned or frame.format.name != "yuv420p" or (frame.width, frame.height) != (wide, high):
            page = _upright(frame)[:high, :wide].copy()
            for piece in on:
                piece.lay(page)
            made = av.VideoFrame.from_ndarray(np.ascontiguousarray(page), format="rgb24")
        else:
            made = frame.reformat(format="yuv420p")
        pts = round(at / float(first.time_base))
        if pts <= last:
            continue                            # two frames for one moment
        made.pts, made.time_base, last = pts, first.time_base, pts
        for packet in picture.encode(made):
            out.mux(packet)
        if found["seconds"] and at - told > 2:
            told = at
            say(min(0.98, at / found["seconds"]))
    for packet in picture.encode():
        out.mux(packet)


# --- Sound --------------------------------------------------------------------------------

def _hear(path: str) -> np.ndarray:
    import av

    parts, same = [], av.AudioResampler(format="fltp", layout="stereo", rate=SOUND)
    with av.open(path) as film:
        if not film.streams.audio:
            return np.zeros((2, 0), "float32")
        lead = 0.0
        for n, frame in enumerate(film.decode(audio=0)):
            if n == 0 and frame.pts is not None and film.streams.video:
                begin = film.streams.video[0].start_time
                base = film.streams.video[0].time_base
                lead = float(frame.pts * frame.time_base) - (float(begin * base) if begin is not None else 0.0)
            parts += [f.to_ndarray() for f in same.resample(frame)]
        parts += [f.to_ndarray() for f in same.resample(None)]
    heard = np.concatenate(parts, axis=1).astype("float32") if parts else np.zeros((2, 0), "float32")
    if lead > 0.01:
        heard = np.pad(heard, ((0, 0), (int(lead * SOUND), 0)))
    elif lead < -0.01:
        heard = heard[:, int(-lead * SOUND):]
    return heard


def _sound(plan: Dict[str, Any], found: Dict[str, Any]) -> np.ndarray:
    """The new voice, as loud as the old one was, over the old sound turned down."""
    from scipy.io import wavfile

    old = _hear(plan["video"])
    rate, voice = wavfile.read(plan["voice"])
    assert rate == SOUND
    voice = voice.astype("float32") / (32768.0 if voice.dtype == np.int16 else 1.0)
    length = max(old.shape[1], len(voice), int(found["seconds"] * SOUND))
    old = np.pad(old, ((0, 0), (0, length - old.shape[1])))
    voice = np.pad(voice, (0, length - len(voice)))
    under = float(plan.get("under", 0.12))
    share = np.ones(length, "float32")
    spoken = [old[:, int(a * SOUND):int(b * SOUND)] for a, b in plan.get("quiet") or []]
    for a, b in plan.get("quiet") or []:
        share[max(0, int(a * SOUND)):int(b * SOUND)] = under
    # Up and down over a third of a second, not at once.
    size = int(0.3 * SOUND)
    total = np.cumsum(np.pad(share, (size // 2 + 1, size - size // 2 - 1), mode="edge"), dtype="float64")
    share = np.pad((total[size:] - total[:-size]) / size, (0, max(0, length - (len(total) - size))), mode="edge")[:length].astype("float32")
    loud = lambda x: float(np.sqrt((x ** 2).mean())) if x.size else 0.0
    was, now = loud(np.concatenate(spoken, axis=1)) if spoken else 0.0, loud(voice[np.abs(voice) > 0.01])
    level = min(6.0, max(0.05, was) / now) if now else 1.0
    mixed = old * share + voice[None] * min(level, 0.16 / now if now else 1.0)
    peak = float(np.abs(mixed).max()) if mixed.size else 0.0
    return mixed * (0.97 / peak) if peak > 0.97 else mixed


def _write_sound(out, stream, sound: np.ndarray) -> None:
    import av

    for start in range(0, sound.shape[1], 1024):
        frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(sound[:, start:start + 1024].astype("float32")), format="fltp", layout="stereo")
        frame.sample_rate, frame.pts = SOUND, start
        for packet in stream.encode(frame):
            out.mux(packet)
    for packet in stream.encode():
        out.mux(packet)


def main(words: List[str]) -> int:
    def tell(share: float) -> None:
        print(json.dumps({"share": round(share, 3)}), flush=True)

    if words[:1] == ["look"] and len(words) == 3:
        found = look(words[1], words[2])
    elif words[:1] == ["make"] and len(words) == 2:
        found = make(json.loads(Path(words[1]).read_text("utf-8")), tell)
    else:
        print(__doc__)
        return 2
    print(json.dumps({"found": found}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
