"""Translate a video: subtitles, a voice for each speaker, and the words on screen.

Give it a video or a recording and a language. What comes back is a draft with the new
video in it, its subtitles as a file, and every line with what was said beside it. A
person corrects a line, or a speaker's voice, in the draft and makes the video again.
Built 2026-12-28 with the add-on toolbox only.

Everything a video holds has an answer here (Osas, the same day: "be exhaustive"):
    what is said        each sentence translated, its numbers checked by code, said again
                        in fewer words when there is no time for it (translation.py)
    who says it         speakers kept apart, a woman's voice for a woman (speech/speakers.py)
    music and sounds    kept, and turned down while the new voice speaks (film.py)
    words on screen     slides, tables, captions: translated in place, as in a document's
                        pictures (picture_words.py)
    what is left        named at the top of the draft: numbers lost, lines that run late,
                        words on screen that stayed, a language without a voice
It says in the picture, and in the file, that a machine made the voice.

What it does not do: move the lips, sing, or read words that move across the picture.
"""
from __future__ import annotations

import io
import json
import re
import shutil
import tempfile
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from fastapi import HTTPException, status

from api import addon

LONGEST_MINUTES = 60
BOTH, VOICE, SUBTITLES = "Subtitles and voice", "Voice", "Subtitles"
MATCH, WOMAN, MAN = "Match each speaker", "A woman", "A man"
# Letters a voice says in a second at its usual pace, measured 2026-12-28 with a sentence
# from a manual. Used to ask for a translation that has time to be said.
PACE = {"en": 14.5, "fr": 14, "es": 13.5, "pt": 12.5, "de": 14, "it": 12, "nl": 13.5, "ru": 12, "vi": 9.5, "ko": 6.5}
USUAL = 1.05
# The first wording may be this much longer than an easy pace allows: a voice can hurry a
# little, and asking for less made the model clip words ("la formation sécu", 2026-12-28).
ROOMY = 1.3
LATE = 0.8                  # seconds a line may start after its speaker did, before a person is told

# What the draft and the picture say, in the language of the video: the heading over what to
# check; a line's number lost; a line that runs late; a line not translated; words on screen
# left; too many pictures; no voice for this language;
# Voices, Speaker, woman, man; Lines; Words on screen; Subtitles; how to correct; a voice hard to tell.
WORDS: Dict[str, Tuple[str, ...]] = {
    "English": ("Check these before anyone relies on it", "Line {n}: missing or changed: {what}", "Line {n} starts late: it is long for its time",
        "Line {n} is not translated", "Words on screen left as they were at {at}: {what}", "Too many slides: words on screen after {at} were not translated",
        "There is no voice for this language yet, so this has subtitles only", "Voices", "Speaker", "woman", "man", "Lines",
        "Words on screen", "Subtitles", "To correct it, choose Edit, change a line or a voice, then press Make the video again.",
        "Speaker {n}: a woman or a man? Check the voice"),
    "Français": ("À vérifier avant de s’y fier", "Ligne {n} : manquant ou modifié : {what}", "La ligne {n} commence en retard : elle est longue pour sa durée",
        "La ligne {n} n’est pas traduite", "Mots à l’écran laissés tels quels à {at} : {what}", "Trop de diapositives : les mots à l’écran après {at} ne sont pas traduits",
        "Aucune voix ne parle encore cette langue : sous-titres seulement", "Voix", "Personne", "femme", "homme", "Lignes",
        "Mots à l’écran", "Sous-titres", "Pour corriger, choisissez Modifier, changez une ligne ou une voix, puis refaites la vidéo.",
        "Personne {n} : une femme ou un homme ? Vérifiez la voix"),
    "Español": ("Compruebe esto antes de confiar en ello", "Línea {n}: falta o ha cambiado: {what}", "La línea {n} empieza tarde: es larga para su tiempo",
        "La línea {n} no está traducida", "Palabras en pantalla sin cambiar en {at}: {what}", "Demasiadas diapositivas: las palabras en pantalla después de {at} no se tradujeron",
        "Aún no hay voz para este idioma, así que solo hay subtítulos", "Voces", "Persona", "mujer", "hombre", "Líneas",
        "Palabras en pantalla", "Subtítulos", "Para corregir, elija Editar, cambie una línea o una voz y vuelva a crear el vídeo.",
        "Persona {n}: ¿mujer u hombre? Compruebe la voz"),
    "Português": ("Confira antes de confiar nisto", "Linha {n}: ausente ou alterado: {what}", "A linha {n} começa atrasada: é longa para o tempo que tem",
        "A linha {n} não está traduzida", "Palavras na tela mantidas em {at}: {what}", "Slides demais: as palavras na tela depois de {at} não foram traduzidas",
        "Ainda não há voz para este idioma, então há apenas legendas", "Vozes", "Pessoa", "mulher", "homem", "Linhas",
        "Palavras na tela", "Legendas", "Para corrigir, escolha Editar, mude uma linha ou uma voz e crie o vídeo de novo.",
        "Pessoa {n}: mulher ou homem? Confira a voz"),
    "Deutsch": ("Vor der Verwendung prüfen", "Zeile {n}: fehlt oder geändert: {what}", "Zeile {n} beginnt zu spät: Sie ist lang für ihre Zeit",
        "Zeile {n} ist nicht übersetzt", "Wörter im Bild unverändert bei {at}: {what}", "Zu viele Folien: Wörter im Bild nach {at} wurden nicht übersetzt",
        "Für diese Sprache gibt es noch keine Stimme, daher nur Untertitel", "Stimmen", "Person", "Frau", "Mann", "Zeilen",
        "Wörter im Bild", "Untertitel", "Zum Korrigieren Bearbeiten wählen, eine Zeile oder Stimme ändern und das Video neu erstellen.",
        "Person {n}: Frau oder Mann? Stimme prüfen"),
    "Italiano": ("Da controllare prima di fidarsi", "Riga {n}: mancante o modificato: {what}", "La riga {n} inizia in ritardo: è lunga per il suo tempo",
        "La riga {n} non è tradotta", "Parole sullo schermo lasciate com’erano a {at}: {what}", "Troppe diapositive: le parole sullo schermo dopo {at} non sono tradotte",
        "Non c’è ancora una voce per questa lingua, quindi ci sono solo i sottotitoli", "Voci", "Persona", "donna", "uomo", "Righe",
        "Parole sullo schermo", "Sottotitoli", "Per correggere, scelga Modifica, cambi una riga o una voce e crei di nuovo il video.",
        "Persona {n}: donna o uomo? Controlli la voce"),
    "Nederlands": ("Controleer dit voordat iemand erop vertrouwt", "Regel {n}: ontbreekt of gewijzigd: {what}", "Regel {n} begint te laat: hij is lang voor de tijd",
        "Regel {n} is niet vertaald", "Woorden in beeld onveranderd op {at}: {what}", "Te veel dia’s: woorden in beeld na {at} zijn niet vertaald",
        "Voor deze taal is er nog geen stem, dus alleen ondertitels", "Stemmen", "Persoon", "vrouw", "man", "Regels",
        "Woorden in beeld", "Ondertitels", "Kies Bewerken om te corrigeren, wijzig een regel of stem en maak de video opnieuw.",
        "Persoon {n}: vrouw of man? Controleer de stem"),
    "Русский": ("Проверьте, прежде чем на это полагаться", "Строка {n}: пропущено или изменено: {what}", "Строка {n} начинается позже: она длинна для своего времени",
        "Строка {n} не переведена", "Слова на экране оставлены в {at}: {what}", "Слишком много слайдов: слова на экране после {at} не переведены",
        "Для этого языка пока нет голоса, поэтому только субтитры", "Голоса", "Человек", "женщина", "мужчина", "Строки",
        "Слова на экране", "Субтитры", "Чтобы исправить, нажмите «Изменить», поправьте строку или голос и создайте видео заново.",
        "Человек {n}: женщина или мужчина? Проверьте голос"),
    "Tiếng Việt": ("Hãy kiểm tra trước khi tin dùng", "Dòng {n}: thiếu hoặc đã thay đổi: {what}", "Dòng {n} bắt đầu trễ: câu dài so với thời gian",
        "Dòng {n} chưa được dịch", "Chữ trên màn hình giữ nguyên lúc {at}: {what}", "Quá nhiều trang chiếu: chữ trên màn hình sau {at} chưa được dịch",
        "Chưa có giọng nói cho ngôn ngữ này nên chỉ có phụ đề", "Giọng nói", "Người", "nữ", "nam", "Các dòng",
        "Chữ trên màn hình", "Phụ đề", "Để sửa, chọn Chỉnh sửa, đổi một dòng hoặc giọng nói rồi tạo lại video.",
        "Người {n}: nữ hay nam? Hãy kiểm tra giọng nói"),
    "中文（简体）": ("使用前请核对", "第 {n} 行：缺失或已更改：{what}", "第 {n} 行开始较晚：句子对其时间来说过长",
        "第 {n} 行未翻译", "{at} 屏幕文字保持原样：{what}", "幻灯片过多：{at} 之后的屏幕文字未翻译",
        "此语言暂无配音，因此只有字幕", "声音", "说话人", "女", "男", "台词",
        "屏幕文字", "字幕", "如需更正，请选择编辑，修改台词或声音，然后重新制作视频。",
        "说话人 {n}：女声还是男声？请核对声音"),
    "한국어": ("사용하기 전에 확인하세요", "{n}번 줄: 누락되었거나 변경됨: {what}", "{n}번 줄이 늦게 시작됨: 시간에 비해 깁니다",
        "{n}번 줄이 번역되지 않음", "{at} 화면 속 단어를 그대로 둠: {what}", "슬라이드가 너무 많음: {at} 이후 화면 속 단어는 번역되지 않음",
        "이 언어는 아직 음성이 없어 자막만 있습니다", "음성", "말하는 사람", "여성", "남성", "대사",
        "화면 속 단어", "자막", "고치려면 편집을 누르고 대사나 음성을 바꾼 뒤 동영상을 다시 만드세요.",
        "말하는 사람 {n}: 여성인가요, 남성인가요? 음성을 확인하세요"),
}


@dataclass
class Line:
    start: float
    end: float
    said: str
    speaker: int = 1
    text: str = ""
    lost: List[str] = field(default_factory=list)
    untranslated: bool = False
    at: float = 0.0             # when the new voice starts, and how long it speaks
    lasts: float = 0.0


@dataclass
class Work:
    """All it takes to make the video again after a person changed a line."""
    document: int
    name: str
    language: str
    make: str
    seconds: float
    picture: bool
    wide: int = 0
    high: int = 0
    lines: List[Line] = field(default_factory=list)
    voices: Dict[int, str] = field(default_factory=dict)        # speaker: "man" or "woman"
    unsure: List[int] = field(default_factory=list)             # speakers whose voice is between the two
    pieces: List[Dict[str, Any]] = field(default_factory=list)
    screen: List[Dict[str, Any]] = field(default_factory=list)  # {"at", "done": [[was, is]], "left": [[was, means]]}
    note: List[int] = field(default_factory=list)               # where the note that a machine speaks hides least
    over: Optional[float] = None                                # words on screen after this were not read


def _refuse(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)


def clock(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


# --- What is said --------------------------------------------------------------------------

def rooms(lines: Sequence[Line], until: float) -> List[float]:
    """Seconds each line may take: until the next one starts, and a little into a silence."""
    out = []
    for n, line in enumerate(lines):
        following = lines[n + 1].start if n + 1 < len(lines) else until
        out.append(max(line.end - line.start, min(following - line.start - 0.08, line.end - line.start + 2.0), 0.4))
    return out


async def translate_lines(into: addon.translation.Translator, work: Work, code: str) -> None:
    pace = PACE.get(code)
    given = [addon.translation.Spoken(line.said, line.speaker, work.voices.get(line.speaker, ""),
                                      max(12, round(room * pace * ROOMY)) if pace and work.make != SUBTITLES else None)
             for line, room in zip(work.lines, rooms(work.lines, work.seconds))]
    for line, made in zip(work.lines, await into.spoken(given)):
        line.text, line.lost, line.untranslated = made.text, made.lost, made.untranslated


# --- The voice ------------------------------------------------------------------------------

async def speak(job: addon.Job, into: Optional[addon.translation.Translator], work: Work, code: str, wav: Path, told) -> None:
    """Every line said by its speaker's voice, in the time that speaker took, as one sound."""
    known = await addon.media.voices()
    fastest = known["fastest"]
    named: Dict[int, str] = {}
    for kind in ("man", "woman"):       # the one who speaks most gets the first voice
        mine = [s for s in work.voices if work.voices[s] == kind]
        mine.sort(key=lambda s: -sum(l.end - l.start for l in work.lines if l.speaker == s))
        named.update({s: known[kind][n % len(known[kind])] for n, s in enumerate(mine)})

    async def say(line: Line, speed: float):
        return await addon.media.say(job, line.text, code, voice=named.get(line.speaker, known["woman"][0]), speed=speed)

    room = rooms(work.lines, work.seconds)
    sounds: List[Any] = []
    for n, line in enumerate(work.lines):
        sound, rate = await say(line, USUAL)
        needs = USUAL * len(sound) / rate / room[n]
        if needs > USUAL:
            if needs > fastest and into:
                # No voice is that quick. The same in fewer words, if there are any.
                few = max(8, round(len(line.text) * fastest / needs * 0.95))
                made = (await into.spoken([addon.translation.Spoken(line.said, line.speaker, work.voices.get(line.speaker, ""), few)], tight=True))[0]
                if not made.untranslated and len(made.lost) <= len(line.lost) and len(made.text) < len(line.text):
                    line.text, line.lost = made.text, made.lost
                    sound, rate = await say(line, USUAL)
                    needs = USUAL * len(sound) / rate / room[n]
            if needs > USUAL:
                sound, rate = await say(line, min(fastest, needs * 1.02))
        sounds.append((sound, rate))
        await told((n + 1) / len(work.lines))
    free = 0.0
    for line, (sound, rate) in zip(work.lines, sounds):
        # After a line that ran over, the next waits for it: two never speak at once.
        line.at, line.lasts = max(line.start, free), len(sound) / rate
        free = line.at + line.lasts + 0.06
    addon.media.write_voice(wav, [(line.at, sound) for line, (sound, _) in zip(work.lines, sounds)], work.seconds)


# --- The words on screen ------------------------------------------------------------------------

async def read_screen(job: addon.Job, into: addon.translation.Translator, work: Work, folder: Path, told, spoken: str) -> None:
    found = await addon.media.translate_screen(job, into, work.document, folder, language=spoken, told=told)
    work.wide, work.high, work.note, work.over = found.wide, found.high, found.corner, found.over
    work.pieces, work.screen = found.pieces, found.stills


# --- Putting it together ---------------------------------------------------------------------------

def shown(work: Work, voiced: bool, code: str) -> List[addon.subtitles.Shown]:
    said = [(line.at, line.at + line.lasts, line.text) if voiced else (line.start, line.end, line.text) for line in work.lines]
    tall = work.high > work.wide > 0
    return addon.subtitles.cut(said, work.seconds, room=28 if tall else 42)


async def build(job: addon.Job, into: Optional[addon.translation.Translator], work: Work, folder: Path, told) -> Tuple[Dict[str, Any], bool]:
    """(the draft's files by name, whether it has a voice)."""
    code = addon.translation.CODES[work.language]
    voiced = work.make != SUBTITLES and code in (await addon.media.voices())["languages"]
    files: Dict[str, Any] = {}
    wav = None
    if voiced:
        wav = folder / "voice.wav"
        await speak(job, into, work, code, wav, lambda share: told(0.0 + 0.6 * share))
    lines = shown(work, voiced, code)
    files["subtitles.srt"] = addon.subtitles.srt(lines).encode("utf-8")
    quiet = sorted([(l.start - 0.1, l.end + 0.1) for l in work.lines] + [(l.at - 0.1, l.at + l.lasts + 0.1) for l in work.lines]) if voiced else []
    if work.picture:
        pieces = list(work.pieces)
        if work.make != VOICE or not voiced:
            for n, each in enumerate(lines):
                image, x, y = addon.subtitles.picture(each.lines, work.wide, work.high)
                image.save(folder / f"line-{n:05d}.png")
                pieces.append({"file": f"line-{n:05d}.png", "x": x, "y": y, "start": each.start, "end": each.end})
        if voiced:
            note, _, _ = addon.subtitles.picture([addon.media.NOTE[work.language]], round(work.wide * 0.62), round(work.high * 0.62))
            note.save(folder / "note.png")
            right, low = work.note or [0, 0]
            pieces.append({"file": "note.png", "start": 0.0, "end": 5.0,
                           "x": work.wide - note.width - round(work.wide * 0.02) if right else round(work.wide * 0.02),
                           "y": work.high - note.height - round(work.high * 0.03) if low else round(work.high * 0.03)})
        await addon.media.make(job, work.document, folder / "film.mp4", folder, pieces=pieces, voice=wav, quiet=quiet,
                               labels={"title": f"{work.name} ({work.language})", "comment": addon.media.NOTE[work.language] if voiced else ""},
                               told=lambda share: told(0.6 + 0.4 * share if voiced else share))
        files["film.mp4"] = folder / "film.mp4"
    elif voiced:
        await addon.media.make(job, work.document, folder / "film.m4a", folder, voice=wav, quiet=quiet,
                               labels={"title": f"{work.name} ({work.language})", "comment": addon.media.NOTE[work.language]})
        files["film.m4a"] = folder / "film.m4a"
    kept = folder / "work.zip"
    with zipfile.ZipFile(kept, "w", zipfile.ZIP_DEFLATED) as out:
        out.writestr("work.json", json.dumps(asdict(work), ensure_ascii=False))
        for name in {piece[key] for piece in work.pieces for key in ("file", "over")}:
            out.write(folder / name, name)
    files["work.zip"] = kept
    return files, voiced


def script(work: Work, files: Dict[str, Any], voiced: bool) -> str:
    """The draft: what to check, the video, and every line to correct."""
    w = WORDS[work.language]
    notes = [] if voiced or work.make == SUBTITLES else [f"- {w[6]}"]
    notes += ["- " + w[15].format(n=s) for s in work.unsure] if voiced else []
    for n, line in enumerate(work.lines, 1):
        if line.untranslated:
            notes.append("- " + w[3].format(n=n))
        elif line.lost:
            notes.append("- " + w[1].format(n=n, what=", ".join(line.lost[:8])))
        if voiced and line.at - line.start > LATE:
            notes.append("- " + w[2].format(n=n))
    for still in work.screen:
        if still["left"]:
            what = "; ".join(f"{was} = {means}" if means else was for was, means in still["left"][:12]) + ("; …" if len(still["left"]) > 12 else "")
            notes.append("- " + w[4].format(at=clock(still["at"]), what=what))
    if work.over is not None:
        notes.append("- " + w[5].format(at=clock(work.over)))
    title = f"{work.name} ({work.language})"
    parts = [f"**{w[0]}**\n\n" + "\n".join(notes)] if notes else []
    if "film.mp4" in files:
        parts.append(f"![{_plain(title)}](video:film)")
    elif "film.m4a" in files:
        parts.append(f"![{_plain(title)}](audio:film)")
    parts += [f"[{w[13]} (.srt)](file:subtitles.srt)", w[14]]
    if work.make != SUBTITLES:
        parts += [f"## {w[7]}", "\n".join(f"- {w[8]} {s}: {w[9] if kind == 'woman' else w[10]}" for s, kind in sorted(work.voices.items()))]
    parts.append(f"## {w[11]}")
    several = len(work.voices) > 1
    for n, line in enumerate(work.lines, 1):
        parts += [f"**{n}.** {clock(line.start)}" + (f" · {w[8]} {line.speaker}" if several else ""), line.text, f"> {line.said}"]
    done = list(dict.fromkeys(tuple(pair) for still in work.screen for pair in still["done"]))
    if done:
        parts += [f"## {w[12]}", "\n".join(f"- {_plain(was)}: {_plain(now)}" for was, now in done)]
    return "\n\n".join(parts)


def _plain(text: str) -> str:
    return re.sub(r"[\[\]\s]+", " ", text).strip()


def corrected(work: Work, content: str) -> bool:
    """Take a person's changes to the draft into the work. False when there are none."""
    w = WORDS[work.language]
    changed = False
    for speaker, kind in re.findall(rf"^- {re.escape(w[8])} (\d+): (.+?)\s*$", content, re.M):
        kind = {w[9].lower(): "woman", w[10].lower(): "man", "woman": "woman", "man": "man"}.get(kind.strip().lower())
        if kind and int(speaker) in work.voices and work.voices[int(speaker)] != kind:
            work.voices[int(speaker)], changed = kind, True
            work.unsure = [s for s in work.unsure if s != int(speaker)]
    # A line is what stands between its number and what was said.
    for number, rest in re.findall(r"^\*\*(\d+)\.\*\*[^\n]*\n(.*?)(?=^>|^\*\*\d+\.\*\*|^## |\Z)", content, re.M | re.S):
        n, text = int(number), " ".join(rest.split())
        if 1 <= n <= len(work.lines) and text and text != " ".join(work.lines[n - 1].text.split()):
            line = work.lines[n - 1]
            line.text, line.untranslated, changed = text, False, True
            line.lost = addon.translation.missing(line.said, text)
    for number, speaker in re.findall(rf"^\*\*(\d+)\.\*\*[^\n]*{re.escape(w[8])} (\d+)", content, re.M):
        n, who = int(number), int(speaker)
        if 1 <= n <= len(work.lines) and who in work.voices and work.lines[n - 1].speaker != who:
            work.lines[n - 1].speaker, changed = who, True
    return changed


# --- The tools ----------------------------------------------------------------------------------------

FORM = {
    "type": "object",
    "properties": {
        "document": {"type": "integer", "format": "document", "title": "Video or recording",
                     "accept": [".mp4", ".mov", ".webm", ".mp3", ".m4a", ".wav"]},
        "language": {"type": "string", "title": "Translate into", "enum": list(addon.translation.LANGUAGES)},
        "make": {"type": "string", "title": "Make", "enum": [BOTH, VOICE, SUBTITLES], "default": BOTH},
        "voice": {"type": "string", "title": "Voice", "enum": [MATCH, WOMAN, MAN], "default": MATCH},
        "words": {"type": "array", "title": "Words to translate your way", "items": {"type": "string", "maxLength": 200}, "maxItems": 50,
                  "description": "Optional, one per line. check valve = clapet anti-retour. A word on its own stays as it is."},
    },
    "required": ["document", "language"],
}


# The form in the other languages of the app, its words as Translate a document has them.
TRANSLATIONS = {
    "de": {
        "title": "Ein Video übersetzen",
        "description": "Untertitel, eine Stimme je Person und die Wörter im Bild, als Entwurf, den Sie korrigieren können.",
        "fields": {
            "document": {"title": "Video oder Aufnahme"}, "language": {"title": "Übersetzen in"}, "make": {"title": "Erstellen"}, "voice": {"title": "Stimme"},
            "words": {"title": "Wörter, die Sie vorgeben",
                      "description": "Optional, eines pro Zeile. check valve = Rückschlagventil. Ein Wort allein bleibt, wie es ist."},
        },
    },
    "es": {
        "title": "Traducir un vídeo",
        "description": "Subtítulos, una voz para cada persona y las palabras en pantalla, en un borrador que puede corregir.",
        "fields": {
            "document": {"title": "Vídeo o grabación"}, "language": {"title": "Traducir al"}, "make": {"title": "Crear"}, "voice": {"title": "Voz"},
            "words": {"title": "Palabras a su manera",
                      "description": "Opcional, una por línea. check valve = válvula de retención. Una palabra sola se deja como está."},
        },
    },
    "fr": {
        "title": "Traduire une vidéo",
        "description": "Sous-titres, une voix pour chaque personne et les mots à l’écran, dans un brouillon à corriger.",
        "fields": {
            "document": {"title": "Vidéo ou enregistrement"}, "language": {"title": "Traduire en"}, "make": {"title": "Créer"}, "voice": {"title": "Voix"},
            "words": {"title": "Mots à traduire à votre façon",
                      "description": "Facultatif, un par ligne. check valve = clapet anti-retour. Un mot seul reste tel quel."},
        },
    },
    "it": {
        "title": "Tradurre un video",
        "description": "Sottotitoli, una voce per ogni persona e le parole sullo schermo, in una bozza da correggere.",
        "fields": {
            "document": {"title": "Video o registrazione"}, "language": {"title": "Traduci in"}, "make": {"title": "Crea"}, "voice": {"title": "Voce"},
            "words": {"title": "Parole da tradurre a modo suo",
                      "description": "Facoltativo, una per riga. check valve = valvola di non ritorno. Una parola da sola resta com’è."},
        },
    },
    "ko": {
        "title": "동영상 번역",
        "description": "자막, 말하는 사람마다의 음성, 화면 속 단어를 고칠 수 있는 초안으로 만듭니다.",
        "fields": {
            "document": {"title": "동영상 또는 녹음"}, "language": {"title": "번역할 언어"}, "make": {"title": "만들기"}, "voice": {"title": "음성"},
            "words": {"title": "원하는 대로 번역할 단어",
                      "description": "선택 사항이며 한 줄에 하나씩 입력합니다. check valve = 체크 밸브. 단어만 쓰면 그대로 둡니다."},
        },
    },
    "nl": {
        "title": "Een video vertalen",
        "description": "Ondertitels, een stem per persoon en de woorden in beeld, als concept dat u kunt corrigeren.",
        "fields": {
            "document": {"title": "Video of opname"}, "language": {"title": "Vertalen naar"}, "make": {"title": "Maken"}, "voice": {"title": "Stem"},
            "words": {"title": "Woorden op uw manier",
                      "description": "Optioneel, één per regel. check valve = terugslagklep. Een los woord blijft zoals het is."},
        },
    },
    "pt": {
        "title": "Traduzir um vídeo",
        "description": "Legendas, uma voz para cada pessoa e as palavras na tela, em um rascunho para corrigir.",
        "fields": {
            "document": {"title": "Vídeo ou gravação"}, "language": {"title": "Traduzir para"}, "make": {"title": "Criar"}, "voice": {"title": "Voz"},
            "words": {"title": "Palavras do seu jeito",
                      "description": "Opcional, uma por linha. check valve = válvula de retenção. Uma palavra sozinha fica como está."},
        },
    },
    "ru": {
        "title": "Перевести видео",
        "description": "Субтитры, голос для каждого человека и слова на экране в черновике, который можно исправить.",
        "fields": {
            "document": {"title": "Видео или запись"}, "language": {"title": "Перевести на"}, "make": {"title": "Создать"}, "voice": {"title": "Голос"},
            "words": {"title": "Слова, которые переводить по-своему",
                      "description": "Необязательно, по одному в строке. check valve = обратный клапан. Слово без перевода остаётся как есть."},
        },
    },
    "vi": {
        "title": "Dịch video",
        "description": "Phụ đề, giọng nói cho từng người và chữ trên màn hình, trong bản nháp có thể sửa.",
        "fields": {
            "document": {"title": "Video hoặc bản ghi âm"}, "language": {"title": "Dịch sang"}, "make": {"title": "Tạo"}, "voice": {"title": "Giọng nói"},
            "words": {"title": "Từ dịch theo cách của bạn",
                      "description": "Không bắt buộc, mỗi dòng một từ. check valve = van một chiều. Từ đứng một mình được giữ nguyên."},
        },
    },
    "zh": {
        "title": "翻译视频",
        "description": "字幕、每位说话人的配音和屏幕文字，生成可修改的草稿。",
        "fields": {
            "document": {"title": "视频或录音"}, "language": {"title": "翻译成"}, "make": {"title": "制作"}, "voice": {"title": "声音"},
            "words": {"title": "按您的方式翻译的词",
                      "description": "可选，每行一个。check valve = 止回阀。单独一个词则保持原样。"},
        },
    },
}


@addon.tool("syntext", "translate_video", title="Translate a video",
            description="Subtitles, a voice for each speaker, and the words on screen, as a draft you can correct.",
            form=FORM, needs="upload", produces="draft", time_limit=3600, translations=TRANSLATIONS)
async def translate_video(job: addon.Job, inputs: Dict[str, Any]) -> None:
    language = inputs["language"]
    code = addon.translation.CODES[language]
    document = await addon.documents.get(job, inputs["document"])
    await addon.media.on_disk(job, document["id"])          # refused now, not after ten minutes
    folder = Path(tempfile.mkdtemp(prefix="syntext-video-"))
    step = _Steps(job)
    try:
        await step.at(0, "Listening")
        heard = await addon.media.listen(job, document["id"], told=lambda share: step.at(25 * share, "Listening"))
        if heard.language == code:
            raise _refuse(f"That recording is already in {language}.")
        if heard.seconds > LONGEST_MINUTES * 60:
            raise _refuse(f"That is {round(heard.seconds / 60)} minutes. Up to {LONGEST_MINUTES} can be translated at once.")
        voice = {WOMAN: "woman", MAN: "man"}.get(inputs.get("voice") or MATCH)
        work = Work(document["id"], document["name"].rsplit(".", 1)[0], language, inputs.get("make") or BOTH, heard.seconds,
                    addon.media.is_video(document["name"]), lines=[Line(s.start, s.end, s.text, s.speaker) for s in heard.sentences],
                    voices={s.number: voice or s.voice for s in heard.speakers},
                    unsure=[] if voice else [s.number for s in heard.speakers if not s.sure])
        into = addon.translation.Translator(job, language, inputs.get("words") or ())
        await step.at(25, "Translating what is said")
        await translate_lines(into, work, code)
        if work.picture:
            await read_screen(job, into, work, folder, lambda share: step.at(30 + 25 * share, "Reading the words on screen"),
                              heard.language)
            work.picture = work.wide > 0            # an .mp4 may hold only sound
        files, voiced = await build(job, into, work, folder, lambda share: step.at(55 + 44 * share, "Making the video"))
        await addon.results.save_draft(
            job, job.workspace_id, title=f"{work.name} ({language})", made_by="Translate a video",
            request=f"Translate {document['name']} into {addon.translation.LANGUAGES[language]}",
            content=script(work, files, voiced), files=files,
            sources=[{"file_id": document["id"], "file_name": document["name"], "page": 1}])
    finally:
        shutil.rmtree(folder, ignore_errors=True)


@addon.tool("syntext", "translate_video_again", title="Make the video again", listed=False,
            description="With the lines and voices as they are in the draft now.",
            form={"type": "object", "properties": {"draft": {"type": "integer", "title": "Draft"}}, "required": ["draft"]},
            needs="upload", produces="nothing", time_limit=3600)
async def again(job: addon.Job, inputs: Dict[str, Any]) -> None:
    draft = await addon.results.read_draft(job, inputs["draft"])
    if draft["workspace_id"] != job.workspace_id:
        raise _refuse("That draft is in another workspace.")
    kept = await addon.results.read_draft(job, draft["id"], "work.zip")
    if not kept:
        raise _refuse("What the video was made from is gone. Translate the video again.")
    folder = Path(tempfile.mkdtemp(prefix="syntext-video-"))
    step = _Steps(job)
    try:
        with zipfile.ZipFile(io.BytesIO(kept)) as held:
            for name in held.namelist():
                (folder / Path(name).name).write_bytes(held.read(name))
        saved = json.loads((folder / "work.json").read_text("utf-8"))
        saved["lines"] = [Line(**line) for line in saved["lines"]]
        saved["voices"] = {int(s): kind for s, kind in saved["voices"].items()}
        work = Work(**saved)
        if not corrected(work, draft["content"]):
            raise _refuse("Nothing in the draft has changed. Correct a line or a voice first, and save.")
        await step.at(0, "Making the video")
        # Without a translator: a person's words are not made shorter for them.
        files, voiced = await build(job, None, work, folder, lambda share: step.at(100 * share, "Making the video"))
        await addon.results.change_draft(job, draft["id"], content=script(work, files, voiced), files=files)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


class _Steps:
    """Progress in hundredths, told when it moves."""

    def __init__(self, job: addon.Job):
        self.job, self.last = job, (-1, "")

    async def at(self, share: float, doing: str) -> None:
        now = (int(share), doing)
        if now != self.last:
            self.last = now
            await self.job.progress(now[0], 100, doing)
        else:
            await self.job.check_stopped()
