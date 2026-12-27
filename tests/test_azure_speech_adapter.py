"""Tests for the Azure Speech adapter, with a fake SDK. No test loads the real one or contacts Azure (M33)."""

import builtins
import importlib.metadata
import logging
import sys
import traceback
from collections.abc import Iterator
from dataclasses import replace

import numpy as np
import pytest
from conftest import AzureRefusals
from fake_azure_speech import FakeSpeechSdk

import media_transcriber.azure_speech_adapter as testee
from media_transcriber.engine import EngineAuthenticationError, EngineServiceError, Profile, Segment

KEY = 'synthetic-key-0123'
CREDENTIALS = testee.AzureCredentials(KEY, 'nowhere')
PROFILE = Profile(name='azure', engine=testee.ENGINE)
SECOND = np.zeros(testee.SAMPLE_RATE, dtype=np.float32)


@pytest.fixture
def model(azure_sdk: FakeSpeechSdk) -> testee.AzureSpeechModel:
    """Provide a model on the fake SDK."""
    return testee.AzureSpeechAdapter(CREDENTIALS).load(PROFILE)


# Recognition


def test_transcribe_sends_the_audio_once_and_returns_timed_segments(
    model: testee.AzureSpeechModel, azure_sdk: FakeSpeechSdk,
) -> None:
    """The SDK counts in ticks of 100 nanoseconds, and an empty final result is no segment."""
    azure_sdk.results = [(5_000_000, 15_000_000, 'Hello.'), (30_000_000, 5_000_000, 'World.'), (40_000_000, 0, '')]
    waveform = np.array([0.0, 0.5, -1.0, 1.0, 1.5], dtype=np.float32)

    assert model.transcribe(waveform, 'zh-CN') == [Segment(0.5, 2.0, 'Hello.'), Segment(3.0, 3.5, 'World.')]

    assert azure_sdk.calls == ['start', 'write', 'close', 'stop']
    # 1.0 has no 16-bit value, so it and everything above it become the largest one instead of wrapping around.
    assert np.frombuffer(azure_sdk.audio[0], '<i2').tolist() == [0, 16384, -32768, 32767, 32767]
    [config] = azure_sdk.configs
    assert (config.region, config.speech_recognition_language, azure_sdk.keys) == ('nowhere', 'zh-CN', {KEY})
    assert azure_sdk.formats == [{'samples_per_second': 16000, 'bits_per_sample': 16, 'channels': 1}]


def test_long_audio_is_sent_in_chunks(model: testee.AzureSpeechModel, azure_sdk: FakeSpeechSdk) -> None:
    """The chunks are complete and in order."""
    waveform = np.arange(2 * testee.CHUNK_SAMPLES + 3, dtype=np.float32) % 1000 / 32768
    model.transcribe(waveform, 'en-US')
    assert [len(chunk) // 2 for chunk in azure_sdk.audio] == [testee.CHUNK_SAMPLES, testee.CHUNK_SAMPLES, 3]
    sent = np.frombuffer(b''.join(azure_sdk.audio), '<i2')
    assert np.array_equal(sent, np.arange(waveform.size) % 1000)


@pytest.mark.parametrize(('code', 'error'), [
    ('AuthenticationFailure', EngineAuthenticationError), ('Forbidden', EngineAuthenticationError),
    ('TooManyRequests', EngineServiceError), ('ConnectionFailure', EngineServiceError),
])
def test_an_error_of_the_service_fails_the_recognition(
    model: testee.AzureSpeechModel, azure_sdk: FakeSpeechSdk, code: str, error: type[Exception],
) -> None:
    """A refused key is told apart from everything else, and results before the error do not count."""
    azure_sdk.results, azure_sdk.error_code = [(0, 1, 'partial')], code
    with pytest.raises(error):
        model.transcribe(SECOND, 'en-US')
    assert azure_sdk.calls[-1] == 'stop'


@pytest.mark.parametrize(('seconds', 'timeout'), [(1, 60), (40, 60), (60, 90)])
def test_a_recognition_that_takes_too_long_fails(azure_sdk: FakeSpeechSdk, seconds: int, timeout: int) -> None:
    """The limit is 1.5 times the audio, and at least a minute. It counts from before the start."""
    times: Iterator[float] = iter([100.0, 100.0 + timeout])
    azure_sdk.silent = True
    model = testee.AzureSpeechModel(CREDENTIALS, monotonic=lambda: next(times))
    with pytest.raises(EngineServiceError, match=f'within {timeout} seconds'):
        model.transcribe(np.zeros(seconds * testee.SAMPLE_RATE, dtype=np.float32), 'en-US')
    assert azure_sdk.calls[-1] == 'stop'


def test_a_session_that_ends_early_fails_and_gets_no_more_audio(
    model: testee.AzureSpeechModel, azure_sdk: FakeSpeechSdk,
) -> None:
    """A transcript of only a part of the audio would look complete."""
    azure_sdk.on_start = lambda recognizer: recognizer.session_stopped.fire()
    with pytest.raises(EngineServiceError, match='before it had all the audio'):
        model.transcribe(SECOND, 'en-US')
    assert azure_sdk.calls == ['start', 'close', 'stop']


@pytest.mark.parametrize('failing', ['start_error', 'write_error'])
def test_an_error_of_the_sdk_still_stops_the_recognition(
    model: testee.AzureSpeechModel, azure_sdk: FakeSpeechSdk, failing: str,
) -> None:
    """A failed start can have opened a session, which would go on costing money."""
    setattr(azure_sdk, failing, RuntimeError(f'with {KEY}'))
    with pytest.raises(EngineServiceError, match='failed with RuntimeError') as raised:
        model.transcribe(SECOND, 'en-US')
    assert azure_sdk.calls[-1] == 'stop'
    assert KEY not in ''.join(traceback.format_exception(raised.value))


def test_an_error_while_stopping_does_not_lose_the_result(
    model: testee.AzureSpeechModel, azure_sdk: FakeSpeechSdk, caplog: pytest.LogCaptureFixture,
) -> None:
    """The result is paid for. The log names only the type of the error, because its text can hold the key."""
    azure_sdk.results, azure_sdk.stop_error = [(0, 10_000_000, 'Hello.')], RuntimeError(f'with {KEY}')
    with caplog.at_level(logging.DEBUG):
        assert model.transcribe(SECOND, 'en-US') == [Segment(0.0, 1.0, 'Hello.')]
    assert 'RuntimeError' in caplog.text and KEY not in caplog.text


# Stopping


def test_stop_ends_a_running_recognition_and_refuses_the_next(
    model: testee.AzureSpeechModel, azure_sdk: FakeSpeechSdk,
) -> None:
    """Shutdown abandons the job, so the recognition must not run on, and no result is returned."""
    azure_sdk.on_start = lambda recognizer: model.stop()
    with pytest.raises(EngineServiceError, match='was stopped'):
        model.transcribe(SECOND, 'en-US')
    assert azure_sdk.calls == ['start', 'close', 'stop']
    with pytest.raises(EngineServiceError, match='was stopped'):
        model.transcribe(SECOND, 'en-US')
    assert azure_sdk.calls == ['start', 'close', 'stop']


def test_stop_ends_the_wait_for_the_service(azure_sdk: FakeSpeechSdk, model: testee.AzureSpeechModel) -> None:
    """All the audio is sent, and the service is silent. The wait ends long before its limit."""
    azure_sdk.silent = True

    class StopsOnClose(list[str]):
        def append(self, call: str) -> None:
            super().append(call)
            if call == 'close':
                model.stop()

    azure_sdk.calls = StopsOnClose()
    with pytest.raises(EngineServiceError, match='was stopped'):
        model.transcribe(SECOND, 'en-US')
    assert azure_sdk.calls == ['start', 'write', 'close', 'stop']


# The adapter


def test_the_credentials_hide_the_key() -> None:
    """A log line or a traceback can show the object."""
    assert KEY not in repr(CREDENTIALS) and 'nowhere' in repr(CREDENTIALS)


@pytest.mark.parametrize(('tag', 'locale'), [
    ('en-US', 'en-US'), ('EN-us', 'en-US'), ('zh-cn', 'zh-CN'), ('en', None), ('zh', None), ('en-GB', None),
    ('zh-Hans-CN', None),
])
def test_only_the_exact_locales_are_supported(tag: str, locale: str | None) -> None:
    """Azure needs a full locale, and a guess would cost money."""
    adapter = testee.AzureSpeechAdapter(None)
    assert adapter.engine_language(tag) == locale
    assert adapter.supported_languages() == {'en-US', 'zh-CN'}


def test_the_engine_is_available_with_the_sdk_and_the_credentials(azure_sdk: FakeSpeechSdk) -> None:
    """The check sends nothing to Azure."""
    assert testee.AzureSpeechAdapter(CREDENTIALS).accelerator_available() is True
    assert testee.AzureSpeechAdapter(None).accelerator_available() is False
    assert azure_sdk.configs == []


@pytest.mark.parametrize('error', [ImportError('no module'), OSError('libssl.so is missing')])
def test_the_engine_is_unavailable_if_the_sdk_does_not_load(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    """The library can be absent, and its native part can lack a dependency."""
    real_import = builtins.__import__

    def fail(name: str, *arguments: object, **options: object) -> object:
        if name.startswith('azure'):
            raise error
        return real_import(name, *arguments, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, '__import__', fail)
    assert testee.AzureSpeechAdapter(CREDENTIALS).accelerator_available() is False


def test_library_version_reports_the_installed_or_absent_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    """`/health` shows the version, or null."""
    installed = {'azure-cognitiveservices-speech': '1.53.2'}

    def version(name: str) -> str:
        if name not in installed:
            raise importlib.metadata.PackageNotFoundError(name)
        return installed[name]

    monkeypatch.setattr(importlib.metadata, 'version', version)
    adapter = testee.AzureSpeechAdapter(None)
    assert adapter.library_version() == '1.53.2'
    installed.clear()
    assert adapter.library_version() is None
    adapter.release()


@pytest.mark.parametrize(('credentials', 'profile', 'message'), [
    (CREDENTIALS, replace(PROFILE, engine='mlx-whisper'), 'mlx-whisper'),
    (CREDENTIALS, replace(PROFILE, decoding={'beam_size': 1}), 'beam_size'),
    (None, PROFILE, 'no credentials'),
])
def test_load_refuses_what_it_cannot_run(
    credentials: testee.AzureCredentials | None, profile: Profile, message: str,
) -> None:
    """A setting that has no effect fails instead of being ignored."""
    with pytest.raises(ValueError, match=message):
        testee.AzureSpeechAdapter(credentials).load(profile)


def test_a_job_is_never_repeated_and_never_rejected_for_whispers_phrases(model: testee.AzureSpeechModel) -> None:
    """Each run is billed (M33), and the rejected phrases are hallucinations of Whisper (M36)."""
    assert testee.AzureSpeechAdapter(None).repeatable is False
    assert model.hallucinates is False


# The guard of the tests


def test_a_test_cannot_import_the_real_sdk(azure_refusals: AzureRefusals) -> None:
    """The attempt fails, and it is recorded even if the code under test swallows the error."""
    assert not any(name.startswith('azure') for name in sys.modules)
    try:
        assert testee.AzureSpeechAdapter(CREDENTIALS).accelerator_available() is False
    finally:
        attempts = azure_refusals.take()
    assert attempts == ['azure']
