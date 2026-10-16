"""Small-to-big: search finds chunks, the answer is written from their pages."""
from api.agents.tools import PAGE_CHARS, as_pages


def _chunk(cid, page, text, page_text):
    return {"chunk_id": cid, "pid": f"c{cid}", "segment_id": 100 + page, "file_id": 1,
            "page_number": page, "content": text, "page_content": page_text}


def test_a_chunk_is_given_its_page():
    page = "E7 ambient sensor failure.\nCheck the sensor plug before the board."
    out = as_pages([_chunk(1, 38, "E7 ambient sensor failure.", page)])
    assert out[0]["content"] == page
    assert out[0]["pid"] == "p138"


def test_two_chunks_of_one_page_become_that_page_once():
    page = "row one\nrow two"
    out = as_pages([_chunk(1, 9, "row one", page), _chunk(2, 9, "row two", page),
                    _chunk(3, 10, "other", "other page")])
    assert [p["page_number"] for p in out] == [9, 10]


def test_a_long_page_keeps_its_chunk():
    page = "x" * (PAGE_CHARS + 1)
    out = as_pages([_chunk(1, 62, "Hi Pressure Switch 670", page)])
    assert out[0]["content"] == "Hi Pressure Switch 670"


def test_a_page_already_read_is_not_added_twice():
    read = {"pid": "p109", "segment_id": 109, "file_id": 1, "page_number": 9, "content": "whole page"}
    out = as_pages([read, _chunk(1, 9, "row", "whole page")])
    assert len(out) == 1 and out[0]["pid"] == "p109"
