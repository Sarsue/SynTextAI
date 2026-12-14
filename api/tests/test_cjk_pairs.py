"""Chinese and Japanese split into words keyword search can match.

Runs against the database the functions live in (20261214_japanese_words);
skipped where there is none.
"""
import asyncio
import os

import pytest


def _q(sql, *args):
    async def run():
        import asyncpg
        conn = await asyncpg.connect(
            host=os.getenv("DATABASE_HOST", "localhost"),
            port=int(os.getenv("DATABASE_PORT", "5432")),
            user=os.getenv("DATABASE_USER", "postgres"),
            password=os.getenv("DATABASE_PASSWORD", ""),
            database=os.getenv("DATABASE_NAME", "syntextai"),
            timeout=3,
        )
        try:
            return await conn.fetchval(sql, *args)
        finally:
            await conn.close()
    try:
        return asyncio.run(run())
    except (OSError, asyncio.TimeoutError) as exc:
        pytest.skip(f"no database: {exc}")


def test_a_chinese_run_becomes_overlapping_pairs():
    assert _q("select public.cjk_pairs($1)", "社会安全税") == "社会 会安 安全 全税"


def test_a_word_broken_across_a_line_is_joined_first():
    # PDF text breaks Chinese words at the line end: 金 / 额.
    assert _q("select public.cjk_pairs($1)", "金\n额") == "金额"


def test_text_without_chinese_is_unchanged():
    s = "Retain your records for 4 years. Conservez vos registres."
    assert _q("select public.cjk_pairs($1)", s) == s


def test_a_lone_character_stays_itself():
    assert _q("select public.cjk_pairs($1)", "税") == "税"


def test_a_chinese_question_matches_a_chinese_page():
    page = "标准扣除额增加。2025 年，所有申报人的标准扣除额均已增加。"
    question = "单身申报人的标准扣除额是多少？"
    assert _q(
        "select to_tsvector('simple', public.cjk_pairs($1)) @@ "
        "plainto_tsquery('simple', public.cjk_pairs($2))",
        page, question,
    ) is False  # every pair must match under plainto's AND...
    assert _q(
        "select to_tsvector('simple', public.cjk_pairs($1)) @@ "
        "replace(plainto_tsquery('simple', public.cjk_pairs($2))::text, ' & ', ' | ')::tsquery",
        page, question,
    ) is True   # ...which is why search ORs them, and ranks by how many match.


def test_japanese_drops_its_grammar_and_keeps_its_words():
    page = _q("select public.cjk_pairs($1)", "標準控除はいくらですか。ダニエルの会社")
    assert page.split() == ["標準控", "準控除", "。ダニエル", "会社"]


def test_one_borrowed_hiragana_is_still_chinese():
    assert _q("select public.cjk_pairs($1)", "优の良品店") .split() == ["优", "の", "良品", "品店"]


def test_an_all_kanji_question_matches_a_japanese_page():
    hit = ("select to_tsvector('simple', public.cjk_pairs($1)) @@ "
           "replace(plainto_tsquery('simple', public.cjk_query($2))::text, ' & ', ' | ')::tsquery")
    page = "単身者の標準控除は、二〇二五年から引き上げられました。"
    assert _q(hit, page, "標準控除") is True
    assert _q(hit, page, "控除額は いくらですか") is False  # 控除額 is not on it
    assert _q(hit, "社会安全税", "社会安全税是多少") is True  # Chinese pages keep their pairs


def test_korean_and_english_questions_are_unchanged():
    for s in ("세금을 납부해야 하나요?", "What is the standard deduction?"):
        assert _q("select public.cjk_query($1)", s) == s
