"""Words in a picture: what must hold whatever the model writes.

Each came from a real manual page on 2026-12-28: a wire painted out with its
label, a legend whose rows ran together, HPS turned into another code while the
legend still said HPS, a label written across the border of its box.
"""
import io

import numpy as np
import pytest
from PIL import Image, ImageDraw

from api.addon import picture_words as w
from api.addon import translation as t


def _sheet(*texts, size=(900, 400), size_of_letters=24, lines=()):
    """A white page with words, and the label found for each: (x, y, words)."""
    page = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(page)
    for line in lines:
        draw.line(line, fill="black", width=3)
    font, found = w._font("x", size_of_letters).main, []
    for x, y, text in texts:
        draw.text((x, y), text, font=font, fill="black")
        a, b, c, d = draw.textbbox((x, y), text, font=font)
        found.append(w.Line((int(a) - 2, int(b) - 2, int(c) + 2, int(d) + 2), text, 0.99))
    out = io.BytesIO()
    page.save(out, "PNG")
    return out.getvalue(), found


def _together(png, lines):
    return [label.text for label in w._together(lines, w._pixels(png), 0)]


def test_only_the_letters_change():
    png, lines = _sheet((300, 180, "Valve"), lines=[(0, 230, 900, 230), (280, 0, 280, 400)])
    new, wrote = w.write(png, {0: "Vanne de service"}, [w.Label([lines[0]])])
    before, after = w._pixels(png), w._pixels(new)
    assert wrote == [0] and (before != after).any()
    x0, y0, x1, y1 = lines[0].box
    after[y0 - 30:y1 + 12, 284:x1 + 400] = before[y0 - 30:y1 + 12, 284:x1 + 400] = 255
    assert (before == after).all()          # both lines are whole, and everything else


def test_a_box_is_never_written_across():
    box = [(200, 100, 420, 100), (420, 100, 420, 160), (420, 160, 200, 160), (200, 160, 200, 100)]
    png, lines = _sheet((230, 115, "Clean it"), lines=box)
    new, wrote = w.write(png, {0: "Nettoyer le condenseur"}, [w.Label([lines[0]])])
    outside = w._pixels(new).copy()
    outside[98:163, 198:423] = 255
    assert wrote == [0] and (outside == 255).all()


def test_what_does_not_fit_stays_as_it_was():
    box = [(200, 100, 300, 100), (300, 100, 300, 140), (300, 140, 200, 140), (200, 140, 200, 100)]
    png, lines = _sheet((215, 105, "Off"), lines=box)
    new, wrote = w.write(png, {0: "Une explication beaucoup trop longue pour cette case"}, [w.Label([lines[0]])])
    assert wrote == [] and (w._pixels(new) == w._pixels(png)).all()


def test_words_over_a_photo_are_left():
    photo = Image.fromarray(np.random.default_rng(1).integers(0, 255, (200, 400, 3), dtype=np.uint8))
    out = io.BytesIO()
    photo.save(out, "PNG")
    label = w.Label([w.Line((100, 80, 220, 110), "RED LED", 0.99)])
    assert w.write(out.getvalue(), {0: "DEL ROUGE"}, [label])[1] == []


def test_a_label_on_two_lines_is_one_and_rows_of_a_list_are_not():
    png, lines = _sheet((300, 100, "Refrigerant piping"), (330, 130, "installation"))
    assert _together(png, lines) == ["Refrigerant piping installation"]
    # A code before each: the model-number chart of Goodman GSZC7 p7.
    png, lines = _sheet((100, 100, "F"), (150, 100, "Flowrater motor"), (100, 130, "T"), (150, 130, "Expansion device"))
    assert sorted(_together(png, lines)) == ["Expansion device", "F", "Flowrater motor", "T"]
    # Dashes before each: the legend of a wiring diagram.
    dashes = [(x, y, x + 12, y) for y in (116, 146) for x in range(60, 140, 18)]
    png, lines = _sheet((150, 100, "HIGH PRESSURE SWITCH"), (150, 130, "INTERNAL OVERLOAD PROTECTOR"), lines=dashes)
    assert len(_together(png, lines)) == 2


def test_a_heading_over_a_rule_is_on_its_own():
    png, lines = _sheet((150, 100, "Expansion Device"), (150, 134, "Flowrater control valve"), lines=[(100, 132, 600, 132)])
    assert len(_together(png, lines)) == 2


@pytest.mark.parametrize("label, speaks", [
    ("Low pressure switch", True), ("No", True), ("COMPRESSOR", True), ("Replace ODU PCB", True),
    ("HPS", False), ("RED", False), ("NO", False), ("BL/PK", False), ("R-410A", False), ("208/230", False), ("24VAC", False), ("vc", False),
])
def test_codes_and_wire_colours_are_kept(label, speaks):
    assert t.says_something(label) is speaks


async def test_a_label_that_lost_its_number_is_asked_for_again_and_then_left():
    asked = []

    async def ask(prompt):
        asked.append(prompt)
        return "1. Attendre 5 min\n2. Remplacer la carte"

    made = await t.translate_labels(ask, {1: "Wait 3 min", 2: "Replace the board"}, "French")
    assert made == {2: "Remplacer la carte"}
    assert len(asked) == 3 and "1 must still have: 3" in asked[1] and "Replace the board" not in asked[1]


class _Job:
    async def check_stopped(self):
        pass


@pytest.fixture
def reader(monkeypatch):
    """Translator whose picture says what the test wants it to say."""
    def make(labels, reply):
        async def ask(self, prompt):
            return reply

        monkeypatch.setattr(w, "find", lambda png, route="": labels)
        monkeypatch.setattr(t.Translator, "ask", ask)
        return t.Translator(_Job(), "Français")
    return make


async def test_a_picture_comes_back_with_what_was_done_and_what_was_not(reader):
    texts = [(50, 40 + 60 * n, f"Valve {word}") for n, word in enumerate(("one", "two", "three", "four", "five"))]
    png, lines = _sheet(*texts)
    lines[4].sure = 0.5
    into = reader([w.Label([line]) for line in lines], "\n".join(f"{n}. Vanne {n}x" for n in range(5)))
    made = await into.picture(png)
    assert len(made.done) == 4 and made.left == [("Valve five", "")] and made.png != png


async def test_a_wiring_diagram_keeps_its_picture_and_gets_a_list(reader):
    png, lines = _sheet((50, 40, "Fan motor"), (50, 100, "Crankcase heater"), (50, 160, "HPS"))
    for line in lines:
        line.turn = 1
    made = await reader([w.Label([line]) for line in lines], "0. Moteur ventilateur\n1. Résistance de carter").picture(png)
    assert made.png == png and made.done == []
    assert made.left == [("Fan motor", "Moteur ventilateur"), ("Crankcase heater", "Résistance de carter")]


@pytest.mark.parametrize("text", ["高达450伏的电压", "• 等待5分钟", "PT-201 压力 3.5 bar"])
def test_chinese_with_numbers_and_letters_has_no_empty_boxes(text):
    font = w._font(text, 40)
    for each, run in font._runs(text):
        for letter in run.replace(" ", ""):
            drawn = lambda c: each.getmask(c).getbbox() and bytes(each.getmask(c))
            assert drawn(letter) != drawn("\U000f1234"), letter       # what a font draws for a letter it lacks
    page = Image.new("L", (600, 80))
    font.write(ImageDraw.Draw(page), (300, 40), text, 255, "mm")
    l, t, r, b = page.getbbox()
    L, T, R, B = font.getbbox(text, anchor="mm")
    assert abs(l - 300 - L) < 5 and abs(r - 300 - R) < 5 and abs(t - 40 - T) < 3 and abs(b - 40 - B) < 3


@pytest.mark.parametrize("second, settled", [("1. 零件\n2. 工具\n3. 螺丝刀\n4. Carrier", [1, 2, 3, 4]), ("1. Part\n2. Tool\n3. Screwdriver\n4. Carrier", [])])
async def test_labels_sent_back_in_english_are_asked_again_and_never_pass_as_done(second, settled):
    asked = []

    async def ask(prompt):
        asked.append(prompt)
        return "1. Part\n2. Tool\n3. Screwdriver\n4. Carrier" if len(asked) == 1 else second

    made = await t.translate_labels(ask, {1: "Part", 2: "Tool", 3: "Screwdriver", 4: "Carrier"}, "Simplified Chinese")
    assert sorted(made) == settled and "came back unchanged, not in Simplified Chinese: 1, 2, 3, 4" in asked[1]

