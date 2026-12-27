"""Tests for the Whisper language table and the mapping from BCP 47 tags."""

import pytest

import media_transcriber.whisper_languages as testee

FASTER_WHISPER_CODES = """
af am ar as az ba be bg bn bo br bs ca cs cy da de el en es et eu fa fi fo fr gl gu ha haw he hi hr ht hu
hy id is it ja jw ka kk km kn ko la lb ln lo lt lv mg mi mk ml mn mr ms mt my ne nl nn no oc pa pl ps pt
ro ru sa sd si sk sl sn so sq sr su sv sw ta te tg th tk tl tr tt uk ur uz vi yi yo zh yue
""".split()
"""`_LANGUAGE_CODES` of faster-whisper 1.2.1, copied from its `tokenizer.py` in the library's order."""


def test_whisper_languages_match_faster_whisper() -> None:
    """The table lists exactly the library's codes. A host check compares them with the installed one (T2)."""
    assert len(FASTER_WHISPER_CODES) == 100
    assert testee.WHISPER_LANGUAGES == frozenset(FASTER_WHISPER_CODES)


@pytest.mark.parametrize(('tag', 'code'), [
    ('en', 'en'),
    ('zh', 'zh'),
    ('zh-CN', 'zh'),
    ('zh-TW', 'zh'),
    ('ZH-Hant-TW', 'zh'),
    ('yue-HK', 'yue'),
    ('haw', 'haw'),
])
def test_whisper_language_maps_the_primary_subtag(tag: str, code: str) -> None:
    """The engine receives the lowercased primary language subtag (DESIGN 5.4)."""
    assert testee.whisper_language(tag) == code


@pytest.mark.parametrize('tag', ['jv', 'tlh', 'x-whatever', 'en_US'])
def test_whisper_language_returns_none_for_unsupported_languages(tag: str) -> None:
    """A primary subtag outside Whisper's codes is unsupported, with no aliases."""
    assert testee.whisper_language(tag) is None
