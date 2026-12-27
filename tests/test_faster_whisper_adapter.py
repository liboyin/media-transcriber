"""Tests for the faster-whisper adapter, with fake `faster_whisper` and `ctranslate2` modules.

Only the CUDA image installs the library (M39). The fake model is an autospec of a class with the signatures of
faster-whisper 1.2.1, so a call that the library would reject fails here too. Its constructor also takes
`**model_kwargs`, which accepts any name, so the tests assert the exact arguments. A host check compares the
adapter with the installed library (T2).
"""

import importlib.metadata
import subprocess
import sys
import types
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from unittest.mock import MagicMock, create_autospec

import numpy as np
import pytest
from hub_cache import add_snapshot

import media_transcriber.faster_whisper_adapter as testee
from media_transcriber.engine import Segment
from media_transcriber.weights import WeightsNotFoundError

SNAPSHOT_FILES = ('config.json', 'model.bin', 'tokenizer.json')


def add_baseline_snapshot(weights_dir: Path) -> Path:
    """Add a complete snapshot of the baseline profile to a test-owned weights directory, and return it."""
    return add_snapshot(weights_dir, testee.BASELINE_PROFILE.model, testee.BASELINE_PROFILE.revision, SNAPSHOT_FILES)


@dataclass
class LibrarySegment:
    """The fields of `faster_whisper.transcribe.Segment` that the adapter reads."""

    start: float
    end: float
    text: str


class LibraryModel:
    """The signatures of `faster_whisper.WhisperModel`, up to the last parameter that the adapter passes."""

    def __init__(
        self, model_size_or_path: str, device: str = 'auto', device_index: int | list[int] = 0,
        compute_type: str = 'default', cpu_threads: int = 0, num_workers: int = 1, download_root: str | None = None,
        local_files_only: bool = False, files: dict[str, object] | None = None, revision: str | None = None,
        use_auth_token: str | bool | None = None, **model_kwargs: object,
    ) -> None:
        """Load nothing."""

    def transcribe(
        self, audio: object, language: str | None = None, task: str = 'transcribe',
    ) -> tuple[Iterator[LibrarySegment], object]:
        """Transcribe nothing."""
        raise NotImplementedError


@pytest.fixture
def whisper_model(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Provide a fake `faster_whisper` module, and return its model class."""
    fake: MagicMock = create_autospec(LibraryModel)
    module = types.ModuleType('faster_whisper')
    module.WhisperModel = fake  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, 'faster_whisper', module)
    return fake


def test_module_imports_and_answers_without_faster_whisper(tmp_path: Path) -> None:
    """On a host without faster-whisper or CTranslate2, the module imports and reports no CUDA."""
    code = (
        'import sys\n'
        "sys.modules.update({'faster_whisper': None, 'faster_whisper.transcribe': None, 'ctranslate2': None})\n"
        'from pathlib import Path\n'
        'from media_transcriber.faster_whisper_adapter import FasterWhisperAdapter\n'
        "adapter = FasterWhisperAdapter(Path('unused'))\n"
        "assert adapter.engine_language('zh-TW') == 'zh'\n"
        "assert 'en' in adapter.supported_languages()\n"
        'assert adapter.accelerator_available() is False\n'
        'adapter.release()\n'
    )

    subprocess.run([sys.executable, '-c', code], cwd=tmp_path, check=True, timeout=60)


def test_baseline_profile_is_full_large_v3_in_float32_without_decoding_settings() -> None:
    """The CUDA baseline is the source revision's model and precision, pinned to a commit."""
    profile = testee.BASELINE_PROFILE

    assert profile.engine == testee.ENGINE == 'faster-whisper'
    assert profile.model == 'Systran/faster-whisper-large-v3'
    assert len(profile.revision) == 40
    assert profile.precision == 'float32'
    assert profile.decoding == {}


def test_adapter_reports_whisper_languages_and_maps_tags(tmp_path: Path) -> None:
    """The adapter offers Whisper's languages and maps a tag to its primary subtag."""
    adapter = testee.FasterWhisperAdapter(tmp_path)

    assert adapter.name == 'faster-whisper'
    assert 'zh' in adapter.supported_languages()
    assert adapter.engine_language('zh-TW') == 'zh'
    assert adapter.engine_language('tlh') is None


def test_load_builds_a_cuda_model_from_the_resolved_snapshot_offline(tmp_path: Path, whisper_model: MagicMock) -> None:
    """The library gets the local snapshot directory, CUDA, the profile's precision and no Hub access."""
    profile = testee.BASELINE_PROFILE
    snapshot = add_baseline_snapshot(tmp_path)

    model = testee.FasterWhisperAdapter(tmp_path).load(profile)

    whisper_model.assert_called_once_with(str(snapshot), device='cuda', compute_type='float32', local_files_only=True)
    assert isinstance(model, testee.FasterWhisperModel)


def test_load_rejects_a_profile_for_another_engine_before_touching_the_weights(
    tmp_path: Path, whisper_model: MagicMock,
) -> None:
    """A profile for another engine fails before the lookup, so even a missing directory is not read."""
    profile = replace(testee.BASELINE_PROFILE, engine='mlx-whisper')

    with pytest.raises(ValueError, match='mlx-whisper'):
        testee.FasterWhisperAdapter(tmp_path / 'missing').load(profile)

    whisper_model.assert_not_called()


def test_load_rejects_decoding_settings(tmp_path: Path, whisper_model: MagicMock) -> None:
    """The adapter accepts no decoding settings yet, so a profile with one fails instead of being ignored."""
    profile = replace(testee.BASELINE_PROFILE, decoding={'beam_size': 1})
    add_baseline_snapshot(tmp_path)

    with pytest.raises(ValueError, match='beam_size'):
        testee.FasterWhisperAdapter(tmp_path).load(profile)

    whisper_model.assert_not_called()


def test_load_fails_without_building_a_model_when_the_weights_are_missing(
    tmp_path: Path, whisper_model: MagicMock,
) -> None:
    """Missing weights stop the load before the library could fall back to a download."""
    with pytest.raises(WeightsNotFoundError):
        testee.FasterWhisperAdapter(tmp_path).load(testee.BASELINE_PROFILE)

    whisper_model.assert_not_called()


def test_load_refuses_a_snapshot_without_a_tokenizer_before_the_library_could_fetch_one(
    tmp_path: Path, whisper_model: MagicMock,
) -> None:
    """Without tokenizer.json, faster-whisper would fetch a tokenizer from the Hub, so the load stops first."""
    snapshot = add_snapshot(tmp_path, testee.BASELINE_PROFILE.model, testee.BASELINE_PROFILE.revision,
                            ('config.json', 'model.bin'))

    with pytest.raises(WeightsNotFoundError, match='tokenizer.json') as caught:
        testee.FasterWhisperAdapter(tmp_path).load(testee.BASELINE_PROFILE)

    assert str(snapshot) in str(caught.value)
    whisper_model.assert_not_called()


def test_transcribe_passes_the_language_and_maps_segments_lazily(tmp_path: Path, whisper_model: MagicMock) -> None:
    """The library gets the waveform, the code and the task, and each segment converts only when consumed."""
    produced: list[LibrarySegment] = []
    scripted = [LibrarySegment(0.0, 1.5, ' hello'), LibrarySegment(1.5, 3.0, 'world ')]

    def library_segments() -> Iterator[LibrarySegment]:
        for segment in scripted:
            produced.append(segment)
            yield segment

    instance = whisper_model.return_value
    instance.transcribe.return_value = (library_segments(), object())
    add_baseline_snapshot(tmp_path)
    model = testee.FasterWhisperAdapter(tmp_path).load(testee.BASELINE_PROFILE)
    waveform = np.zeros(16000, dtype=np.float32)

    segments = iter(model.transcribe(waveform, 'zh'))

    instance.transcribe.assert_called_once_with(waveform, language='zh', task='transcribe')
    assert produced == []
    assert next(segments) == Segment(0.0, 1.5, ' hello')
    assert len(produced) == 1
    assert list(segments) == [Segment(1.5, 3.0, 'world ')]
    model.stop()  # nothing to stop: the work ends with the process (DESIGN 5.9)


@pytest.mark.parametrize(('devices', 'available'), [(0, False), (1, True), (2, True)])
def test_accelerator_available_asks_ctranslate2_for_cuda_devices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, devices: int, available: bool,
) -> None:
    """The accelerator is available when CTranslate2 sees at least one CUDA device."""
    ctranslate2 = types.ModuleType('ctranslate2')
    ctranslate2.get_cuda_device_count = lambda: devices  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, 'ctranslate2', ctranslate2)
    assert testee.FasterWhisperAdapter(tmp_path).accelerator_available() is available


def test_accelerator_available_is_false_without_ctranslate2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Where CTranslate2 is not installed, as on macOS, the accelerator is reported unavailable instead of raising."""
    monkeypatch.setitem(sys.modules, 'ctranslate2', None)
    assert testee.FasterWhisperAdapter(tmp_path).accelerator_available() is False


def test_library_version_reports_installed_or_absent_distribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The adapter reports faster-whisper's installed version, or None when it is absent."""
    adapter = testee.FasterWhisperAdapter(tmp_path)
    monkeypatch.setattr(importlib.metadata, 'version', lambda name: '1.2.1' if name == 'faster-whisper' else '0.0.0')
    assert adapter.library_version() == '1.2.1'

    def missing(name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, 'version', missing)
    assert adapter.library_version() is None
    adapter.release()
