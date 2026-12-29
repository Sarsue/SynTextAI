"""Speech and the graphics card (speech/app.py), with no card and no Whisper: which
one hears a recording, and that a card that fails never costs anybody one."""
import sys
import types

import numpy
import pytest

from speech import app as speech


@pytest.fixture
def heard(monkeypatch):
    """Whisper, as a list of the devices it was loaded on. "cuda" fails if in `broken`."""
    loaded, broken = [], set()

    class Model:
        def __init__(self, name, device, compute_type):
            loaded.append(device)
            self.device = device

        def transcribe(self, *args, **options):
            if self.device in broken:
                raise RuntimeError("CUDA failed with error out of memory")
            return iter([types.SimpleNamespace(start=0, end=1, text="hello")]), types.SimpleNamespace(language="en")

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr(speech, "_model", None)
    monkeypatch.setattr(speech, "_device", "cpu")
    monkeypatch.setattr(speech, "_card", {"state": "not needed yet", "why": ""})
    monkeypatch.setattr(speech, "_cuda_available", lambda: True)
    monkeypatch.setattr(speech, "LIBRARIES_DIR", "")
    monkeypatch.delenv("SPEECH_DEVICE", raising=False)
    return loaded, broken


SOUND = numpy.zeros(16000, dtype="float32")


def test_the_gpu_container_uses_the_card_at_once(heard):
    assert speech._hear(SOUND, None)[1] == "en"
    assert heard[0] == ["cuda"]


def test_a_card_that_fails_hands_the_recording_to_the_processor(heard):
    loaded, broken = heard
    broken.add("cuda")
    pieces, language = speech._hear(SOUND, None)
    assert [p.text for p in pieces] == ["hello"] and loaded == ["cuda", "cpu"]
    speech._hear(SOUND, None)
    assert loaded == ["cuda", "cpu"]        # and is not tried again for each window


def test_a_card_that_cannot_load_the_model_hands_over_too(heard, monkeypatch):
    real = sys.modules["faster_whisper"].WhisperModel

    def full(name, device, compute_type):
        if device == "cuda":
            raise RuntimeError("out of memory")
        return real(name, device, compute_type)

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=full))
    assert speech._hear(SOUND, None)[1] == "en"
    assert speech._device == "cpu" and speech._card["then"] == "not needed yet"


def test_a_real_fault_is_still_reported(heard):
    heard[1].update({"cuda", "cpu"})
    with pytest.raises(RuntimeError):
        speech._hear(SOUND, None)


def test_without_docker_the_processor_works_until_the_card_is_ready(heard, monkeypatch):
    monkeypatch.setattr(speech, "LIBRARIES_DIR", "somewhere")
    monkeypatch.setattr(speech.threading, "Thread", lambda **k: types.SimpleNamespace(start=lambda: None))
    speech._hear(SOUND, None)
    assert speech._card["state"] == "getting ready"
    speech._card["state"] = "ready"
    speech._hear(SOUND, None)
    assert heard[0] == ["cpu", "cuda"]


def test_a_card_that_does_not_pass_its_trial_is_not_used(heard, monkeypatch, tmp_path):
    monkeypatch.setattr(speech, "LIBRARIES_DIR", str(tmp_path))
    monkeypatch.setattr(speech, "_fetch_libraries", lambda: tmp_path)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(speech.subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=3221226505, stderr=""))
    speech._prepare_card()
    assert speech._card["state"] == "not used" and "3221226505" in speech._card["why"]
    speech._hear(SOUND, None)
    assert heard[0] == ["cpu"]


def test_a_library_that_is_not_the_one_expected_is_refused(monkeypatch, tmp_path):
    import requests

    class Reply:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def raise_for_status(self): pass
        def iter_content(self, size): return [b"something else"]

    monkeypatch.setattr(requests, "get", lambda *a, **k: Reply())
    monkeypatch.setattr(speech, "LIBRARIES_DIR", str(tmp_path / "nvidia"))
    with pytest.raises(RuntimeError, match="not the file expected"):
        speech._fetch_libraries()


def test_words_heard_after_the_sound_ended_are_not_kept():
    """From a real lecture, cut at 600 s (2026-12-29): the last three were never said."""
    from types import SimpleNamespace as Piece

    heard = [Piece(start=581.0, end=590.0, text=" So we check each student."), Piece(start=590.0, end=605.5, text=" match, interviewing."),
             *[Piece(start=at, end=at + 2, text=" you") for at in (605.5, 607.5, 609.5)]]
    assert speech.inside(heard, 600.0) == [(581.0, 590.0, " So we check each student."), (590.0, 600.0, " match, interviewing.")]
    assert speech.inside([Piece(start=599.7, end=600.2, word=" yes"), Piece(start=599.97, end=599.97, word=" you."),
                          Piece(start=600.0, end=600.4, word=" you")], 600.0) == [(599.7, 600.0, " yes")]
