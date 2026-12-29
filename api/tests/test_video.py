"""Translate a video: what holds whatever the model writes and whoever speaks.

The film tests make a small video whose every second is known, and read the new one back.
"""
import json
from pathlib import Path

import numpy as np
import pytest

import api.builtin  # noqa: F401  declares the built-in tools, as the app and the worker do
from api.addon import film, media, subtitles, translation
from api.builtin import translate_video as v

av = pytest.importorskip("av")


# --- Sentences ----------------------------------------------------------------------

def _words(text, start=0.0, each=0.3, pauses=()):
    out, at = [], start
    for n, word in enumerate(text.split()):
        at += dict(pauses).get(n, 0)
        out.append({"start": at, "end": at + each * 0.9, "text": " " + word})
        at += each
    return out


def test_words_become_sentences_as_they_are_said():
    found = media.sentences(_words("Turn it off. Wait 4.5 minutes! Dr. Smith will check"))
    assert [s.text for s in found] == ["Turn it off.", "Wait 4.5 minutes!", "Dr. Smith will check"]
    assert found[1].start == pytest.approx(0.9) and found[0].end < found[1].start
    # So does another person, who may not wait for the end of it.
    both = [{**w, "speaker": 1 + (n > 1)} for n, w in enumerate(_words("is it off yes it is"))]
    assert [(s.speaker, s.text) for s in media.sentences(both)] == [(1, "is it"), (2, "off yes it is")]
    # A silence ends one, whatever the punctuation.
    assert [s.text for s in media.sentences(_words("yes well then go", pauses=[(2, 2.0)]))] == ["yes well", "then go"]


def test_a_very_long_sentence_is_cut_where_it_breathes():
    text = " ".join(["word"] * 30) + ", " + " ".join(["more"] * 40)
    found = media.sentences(_words(text))
    assert len(found) >= 2 and found[0].text.endswith(",") and all(s.end - s.start <= media.LONGEST + 0.4 for s in found)
    assert " ".join(s.text for s in found) == text


# --- Subtitles ------------------------------------------------------------------------

LONG = ("Before you open the panel, turn off the power at the main switch, wait five minutes for the capacitors "
        "to empty, and check with a meter that there is no voltage left.")


@pytest.mark.parametrize("text, room", [
    (LONG, 42), (LONG, 28), ("Coupez l’alimentation : attendez 5 minutes ! Est-ce clair ?", 42),
    ("打开面板之前，请先切断总电源，等待五分钟让电容器放电，然后用万用表确认没有残余电压。之后再继续。", 42), ("Donaudampfschifffahrtsgesellschaftskapitänsmützenabzeichen", 42),
])
def test_subtitles_fit_two_lines_and_lose_nothing(text, room):
    shown = subtitles.cut([(1.0, 9.0, text)], 12.0, room)
    assert all(1 <= len(s.lines) <= 2 and all(subtitles._wide(line) <= room for line in s.lines) for s in shown)
    squeeze = lambda t: "".join(t.split()).replace("\u00a0", "")
    assert squeeze("".join(line for s in shown for line in s.lines)) == squeeze(text)
    assert all(a.end < b.start for a, b in zip(shown, shown[1:])) and shown[0].start == 1.0 and shown[-1].end <= 12.0


def test_a_short_word_stays_long_enough_to_read_but_not_over_the_next():
    a, b = subtitles.cut([(1.0, 1.3, "Oui."), (2.0, 4.0, "Bien sûr.")], 10)
    assert a.end == pytest.approx(1.96) and b.start == 2.0


def test_the_files_are_what_players_read():
    shown = subtitles.cut([(3661.5, 3663.0, "A < B & C")], 4000)
    assert subtitles.srt(shown).startswith("1\n01:01:01,500 --> 01:01:03,000\nA < B & C\n")
    assert subtitles.vtt(shown).startswith("WEBVTT\n\n01:01:01.500 --> 01:01:03.000\nA &lt; B &amp; C\n")


# --- What is said ----------------------------------------------------------------------------

async def test_a_line_that_lost_its_number_is_asked_again_and_named():
    asked = []

    async def ask(prompt):
        asked.append(prompt)
        return "1. (speaker 1, a woman) Attendez 5 minutes.\n2. Serrez à 54 Nm."

    lines = {1: translation.Spoken("Wait 5 minutes.", 1, "woman", 30), 2: translation.Spoken("Tighten to 45 Nm.", 2, "man", 30)}
    made = await translation.translate_spoken(ask, lines, "French", before=["Bonjour."])
    assert made[1] == ("Attendez 5 minutes.", []) and made[2] == ("Serrez à 54 Nm.", ["45"])
    assert "1. (speaker 1, a woman, 30 letters fit) Wait 5 minutes." in asked[0] and "Bonjour." in asked[0]
    assert len(asked) == 3 and "2 must still have: 45" in asked[1] and "Wait 5 minutes" not in asked[1]


def _work(**more):
    given = dict(document=1, name="Safety", language="Français", make=v.BOTH, seconds=20.0, picture=True, wide=640, high=360,
                 lines=[v.Line(1, 3, "Wait 5 minutes.", 1, "Attendez 5 minutes."), v.Line(4, 6, "Why?", 2, "Pourquoi ?")],
                 voices={1: "man", 2: "woman"})
    return v.Work(**{**given, **more})


def test_a_line_may_use_the_silence_after_it_but_not_the_next_line():
    lines = [v.Line(1, 3, "a"), v.Line(3.5, 5, "b"), v.Line(15, 16, "c")]
    assert v.rooms(lines, 20) == pytest.approx([2.42, 3.5, 3.0])


async def test_voices_match_and_never_speak_at_once(monkeypatch, tmp_path):
    from scipy.io import wavfile

    said = []

    async def voices():
        return {"languages": ["fr"], "man": ["M1", "M2"], "woman": ["F1", "F2"], "slowest": 0.85, "fastest": 1.35}

    async def say(job, text, language, *, voice, speed):
        said.append((text, voice, round(speed, 2)))
        seconds = len(text) * 0.1 * 1.05 / speed
        return np.sin(np.arange(int(seconds * 48000)) * 0.05).astype("float32") * 0.3, 48000

    class Into:
        async def spoken(self, lines, tight=False):
            assert tight and lines[0].room < 40
            return [translation.Text("court " * 3, [], False)]

    monkeypatch.setattr(v.addon.media, "voices", voices)
    monkeypatch.setattr(v.addon.media, "say", say)
    work = _work(voices={1: "man", 2: "woman", 3: "man"}, lines=[
        v.Line(1, 3, "a", 1, "x" * 22), v.Line(3.2, 5, "b", 2, "y" * 40), v.Line(5.2, 7, "c", 3, "z" * 10)])

    async def told(share):
        pass

    await v.speak(None, Into(), work, "fr", tmp_path / "v.wav", told)
    assert [voice for _, voice, _ in said if _][:1] == ["M1"] and {"F1", "M2"} <= {voice for _, voice, _ in said}
    assert work.lines[1].text == "court " * 3                    # forty letters in under two seconds: said shorter
    assert all(speed <= 1.35 for _, _, speed in said)
    for a, b in zip(work.lines, work.lines[1:]):
        assert b.at >= a.at + a.lasts and b.at >= b.start
    rate, sound = wavfile.read(tmp_path / "v.wav")
    assert rate == 48000 and abs(sound[:47000]).max() == 0 and abs(sound[48000:60000]).max() > 1000


# --- The draft, and a person's changes ------------------------------------------------------------

def test_the_draft_names_what_to_check_and_takes_corrections():
    work = _work(screen=[{"at": 65.0, "done": [["Valve", "Vanne"]], "left": [["Heater", "Résistance"], ["Vlv", ""]]}])
    work.lines[0].lost, work.lines[1].at = ["5"], 6.0
    text = v.script(work, {"film.mp4": b"", "subtitles.srt": b""}, True)
    assert "- Ligne 1 : manquant ou modifié : 5" in text and "- La ligne 2 commence en retard" in text
    assert "laissés tels quels à 1:05 : Heater = Résistance; Vlv" in text
    assert "![Safety (Français)](video:film)" in text and "(file:subtitles.srt)" in text and "- Valve: Vanne" in text
    assert not v.corrected(work, text)
    text = text.replace("Attendez 5 minutes.", "Patientez 5 minutes,\nmerci.").replace("- Personne 2: femme", "- Personne 2: homme")
    text = text.replace("**2.** 0:04 · Personne 2", "**2.** 0:04 · Personne 1")
    assert v.corrected(work, text)
    assert work.lines[0].text == "Patientez 5 minutes, merci." and work.lines[0].lost == [] and work.lines[1].text == "Pourquoi ?"
    assert work.voices == {1: "man", 2: "man"} and work.lines[1].speaker == 1


def test_every_language_has_every_word():
    assert set(v.WORDS) == set(translation.LANGUAGES) == set(translation.CODES) == set(media.NOTE)
    assert {len(words) for words in v.WORDS.values()} == {16}


def test_a_language_without_a_voice_says_so():
    work = _work(language="中文（简体）")
    assert "此语言暂无配音" in v.script(work, {"film.mp4": b""}, False)


# --- The film ---------------------------------------------------------------------------------------

RED, BLUE = (200, 30, 30), (30, 30, 200)


@pytest.fixture
def clip(tmp_path):
    """Six seconds: white with a red mark until 4 s, a black bar passing over it at 2 s; then grey. A steady tone."""
    path = tmp_path / "in.mp4"
    with av.open(str(path), "w") as out:
        picture = out.add_stream("libx264", rate=25, options={"crf": "18"})
        picture.width, picture.height, picture.pix_fmt = 320, 180, "yuv420p"
        sound = out.add_stream("aac", rate=48000, layout="stereo")
        for n in range(150):
            page = np.full((180, 320, 3), 255 if n < 100 else 90, "uint8")
            if n < 100:
                page[60:100, 100:180] = RED
            if 45 <= n < 60:
                page[:, 90:190] = 0
            for packet in picture.encode(av.VideoFrame.from_ndarray(page, format="rgb24")):
                out.mux(packet)
        for packet in picture.encode():
            out.mux(packet)
        film._write_sound(out, sound, (0.2 * np.sin(np.arange(6 * 48000) * 2 * np.pi * 300 / 48000))[None].repeat(2, 0))
    return path


def _at(path, second):
    with av.open(str(path)) as made:
        for frame in made.decode(video=0):
            if frame.time >= second - 0.01:
                return frame.to_ndarray(format="rgb24").astype(int)


def test_the_pictures_that_hold_still_are_found(clip, tmp_path):
    found = film.look(str(clip), str(tmp_path))
    assert (found["wide"], found["high"]) == (320, 180) and found["seconds"] == pytest.approx(6, abs=0.1)
    starts = [round(s["start"]) for s in found["stills"]]
    assert starts[0] == 0 and 4 in starts


def test_a_piece_shows_only_over_what_it_replaces(clip, tmp_path):
    from PIL import Image

    Image.new("RGB", (80, 40), BLUE).save(tmp_path / "new.png")
    Image.fromarray(_at(clip, 1)[60:100, 100:180].astype("uint8")).save(tmp_path / "old.png")
    plan = {"video": str(clip), "into": str(tmp_path / "out.mp4"), "folder": str(tmp_path),
            "pieces": [{"file": "new.png", "over": "old.png", "x": 100, "y": 60, "start": 0, "end": 6}], "labels": {"comment": "Made by AI"}}
    film.make(plan)
    blue = lambda s: abs(_at(tmp_path / "out.mp4", s)[80, 140] - BLUE).max() < 40
    assert blue(1) and not blue(2.1) and blue(3.5) and not blue(5)
    assert abs(_at(tmp_path / "out.mp4", 5)[80, 140] - 90).max() < 12
    with av.open(str(tmp_path / "out.mp4")) as made:
        assert made.metadata.get("comment") == "Made by AI" and made.streams.audio and float(made.duration) / 1e6 == pytest.approx(6, abs=0.1)


def test_the_old_sound_goes_down_only_while_the_voice_speaks(clip, tmp_path):
    from scipy.io import wavfile

    voice = np.zeros(6 * 48000)
    voice[2 * 48000:4 * 48000] = 0.1 * np.sin(np.arange(2 * 48000) * 2 * np.pi * 900 / 48000)
    wavfile.write(tmp_path / "v.wav", 48000, (voice * 32767).astype("int16"))
    film.make({"video": str(clip), "into": str(tmp_path / "out.mp4"), "folder": str(tmp_path), "voice": str(tmp_path / "v.wav"), "quiet": [[2, 4]]})
    heard = film._hear(str(tmp_path / "out.mp4"))[0]

    def tone(hertz, start, end):
        part = heard[int(start * 48000):int(end * 48000)]
        return abs(np.fft.rfft(part * np.hanning(len(part))))[int(round(hertz * len(part) / 48000))] / len(part)

    assert tone(300, 2.5, 3.5) < 0.2 * tone(300, 0.5, 1.5) and tone(300, 4.6, 5.6) > 0.8 * tone(300, 0.5, 1.5)
    assert tone(900, 2.5, 3.5) > 3 * tone(300, 2.5, 3.5) and tone(900, 0.5, 1.5) < 0.05 * tone(300, 0.5, 1.5)
    # Nothing was drawn, so the picture is the very same one.
    assert abs(_at(tmp_path / "out.mp4", 1) - _at(clip, 1)).max() == 0


def test_a_recording_without_a_picture_stays_one(clip, tmp_path):
    from scipy.io import wavfile

    with av.open(str(clip)) as source, av.open(str(tmp_path / "only.m4a"), "w", format="mp4") as out:
        film._copy(source, source.streams.audio[0], out, out.add_stream_from_template(source.streams.audio[0]))
    wavfile.write(tmp_path / "v.wav", 48000, np.zeros(48000, "int16"))
    film.make({"video": str(tmp_path / "only.m4a"), "into": str(tmp_path / "out.m4a"), "folder": str(tmp_path), "voice": str(tmp_path / "v.wav")})
    found = film.about(str(tmp_path / "out.m4a"))
    assert not found["picture"] and found["sound"] and found["seconds"] == pytest.approx(6, abs=0.1)
