"""Tests for the Whisper language table and the mapping from BCP 47 tags."""

import pytest

import media_transcriber.whisper_languages as testee


def test_whisper_languages_is_the_complete_table() -> None:
    """Whisper has 100 codes. The host check of the CUDA image compares them with the installed library (T2)."""
    assert len(testee.WHISPER_LANGUAGES) == 100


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
