"""Audio and video (api/ingestion/media.py): minutes as pages, times as citations."""
import pytest

from api.ingestion import SUPPORTED_EXTENSIONS, place_label
from api.ingestion.media import MediaProcessor, clock, is_media, minute_units


def test_speech_is_grouped_by_the_minute_it_starts_in():
    units = minute_units([
        {"start": 2.0, "end": 9.5, "text": " Welcome. "},
        {"start": 58.0, "end": 64.0, "text": "This starts in minute one."},
        {"start": 64.5, "end": 70.0, "text": "This is minute two."},
        {"start": 200.0, "end": 205.0, "text": "   "},
        {"start": 721.0, "end": 730.0, "text": "Minute thirteen."},
    ])
    assert [u["page_num"] for u in units] == [1, 2, 13]
    assert units[0]["text"] == "Welcome. This starts in minute one."
    assert units[0]["flags"] == {"type": "media", "start_time": 2.0, "end_time": 64.0}
    assert units[2]["flags"]["start_time"] == 721.0


def test_times_read_like_a_player():
    assert clock(0) == "0:00"
    assert clock(724.6) == "12:04"
    assert clock(3729) == "1:02:09"


def test_a_citation_into_a_recording_names_the_time():
    assert place_label("call.mp3", 13) == "at 12:00"
    assert place_label("demo.MP4", 1) == "at 0:00"


def test_recordings_are_supported_and_recognised():
    for ext in ("mp3", "m4a", "wav", "mp4", "mov", "webm"):
        assert ext in SUPPORTED_EXTENSIONS
        assert is_media(f"x.{ext.upper()}")
    assert not is_media("x.pdf") and not is_media("noext")


def test_the_composer_cites_the_second_the_speech_starts():
    from api.services.answer_composer import AnswerComposer
    rows = [{"content": "The budget is 84,000.", "file_url": "https://docs/x/ops.mp3",
             "file_name": "ops.mp3", "page_number": 2,
             "meta_data": {"source_type": "mp3", "flags": {"type": "media", "start_time": 74.2, "end_time": 80.0}}}]
    context, sources = AnswerComposer()._format_context_and_sources(rows)
    assert sources[1] == ("ops.mp3 (at 1:14)", "https://docs/x/ops.mp3#t=74")
    assert "ops.mp3, at 1:00" in context


def test_the_benchmark_reads_times_and_sheets():
    from api.evals.run_benchmark import parse_citations
    answer = ("[a.pdf (Page 9)](https://d/a.pdf#page=9), [b.xlsx (Sheet 2)](https://d/b.xlsx#page=2), "
              "[c.mp3 (at 12:04)](https://d/c.mp3#t=724)")
    assert parse_citations(answer) == [("a.pdf", 9), ("b.xlsx", 2), ("c.mp3", 13)]
    assert parse_citations("see c.mp4 (at 1:02:09)") == [("c.mp4", 63)]


@pytest.mark.asyncio
async def test_without_the_speech_service_a_recording_says_how_to_turn_it_on(monkeypatch):
    monkeypatch.delenv("SPEECH_URL", raising=False)
    result = await MediaProcessor(store=None).process(
        file_data=b"", file_id=1, user_id=1, filename="call.mp3", file_url="https://docs/x/call.mp3")
    assert result["success"] is False
    assert "COMPOSE_PROFILES" in result["error"]
