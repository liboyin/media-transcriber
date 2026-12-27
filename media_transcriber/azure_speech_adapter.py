"""The Azure Speech engine adapter, which sends audio to a paid cloud service (DESIGN section 8, M33).

The behavior is that of `youtube-whisperer`'s `azure_transcriber.py` at its tag `monolith-final`:
continuous recognition, a timeout of 1.5 times the audio's duration but at least 60 seconds, and a stop
after every start. The audio comes from memory instead of a WAV file.

Two rules protect the key. No text of the SDK leaves this module, because an error or an event can repeat
the configuration. The credentials hide the key in their own representation.
"""

import contextlib
import importlib.metadata
import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from media_transcriber.audio import SAMPLE_RATE
from media_transcriber.engine import EngineAuthenticationError, EngineServiceError, Profile, Segment, Waveform

if TYPE_CHECKING:
    import azure.cognitiveservices.speech as speechsdk

__all__ = ['ENGINE', 'AzureCredentials', 'AzureSpeechAdapter', 'AzureSpeechModel']

logger = logging.getLogger(__name__)

ENGINE = 'azure-speech'
"""The name that profiles use and that `/health` shows. The coordinator checks it (M38)."""

LOCALES = ('en-US', 'zh-CN')
"""The supported languages. Azure needs a full locale, so a bare `en` or `zh` is not one of them."""

TICKS_PER_SECOND = 10_000_000
"""The SDK counts time in units of 100 nanoseconds."""

TIMEOUT_FACTOR = 1.5
MINIMUM_TIMEOUT_SECONDS = 60.0
"""The floor covers the start of a session, which would otherwise end the wait for a short clip."""

CHUNK_SAMPLES = 10 * SAMPLE_RATE
"""How much audio is converted at once, so that the conversion needs little memory of its own."""


@dataclass(frozen=True)
class AzureCredentials:
    """The key and the region of the user's Azure Speech resource."""

    key: str = field(repr=False)
    region: str


class _Recognition:
    """What the callbacks of one recognition report. The SDK calls them on its own threads."""

    def __init__(self) -> None:
        """Start without a result."""
        self.segments: list[Segment] = []
        self.error_code: str | None = None
        self.ended = threading.Event()

    def recognized(self, event: speechsdk.SpeechRecognitionEventArgs) -> None:
        """Keep a final result. The last one can be empty."""
        result = event.result
        if result.text:
            start = result.offset / TICKS_PER_SECOND
            self.segments.append(Segment(start, start + result.duration / TICKS_PER_SECOND, result.text))

    def canceled(self, event: speechsdk.SpeechRecognitionCanceledEventArgs) -> None:
        """End on an error, or on the end of the audio, which the SDK also reports as a cancellation."""
        details = event.cancellation_details
        if details.reason.name == 'Error':
            self.error_code = details.code.name
        self.ended.set()

    def stopped(self, event: object) -> None:
        """End when the session ends."""
        self.ended.set()


class AzureSpeechModel:
    """A connection to Azure Speech for one waveform after another. Each one is billed."""

    hallucinates = False

    def __init__(
        self, credentials: AzureCredentials, monotonic: Callable[[], float] = time.monotonic,
        minimum_timeout: float = MINIMUM_TIMEOUT_SECONDS,
    ) -> None:
        """Keep the credentials. Nothing is sent before `transcribe`."""
        self._credentials = credentials
        self._monotonic = monotonic
        self._minimum_timeout = minimum_timeout
        self._stopping = threading.Event()
        self._running: _Recognition | None = None

    def stop(self) -> None:
        """End a running `transcribe` soon, and refuse every later one. Safe to call from any thread."""
        self._stopping.set()
        running = self._running
        if running is not None:
            running.ended.set()

    def transcribe(self, waveform: Waveform, language: str) -> Sequence[Segment]:
        """Send a waveform to Azure and wait for the whole result.

        Args:
            waveform: The decoded audio.
            language: One of `LOCALES`.

        Returns:
            The segments in time order.

        Raises:
            EngineAuthenticationError: If Azure refuses the key or the region.
            EngineServiceError: If Azure or the SDK fails, if the recognition takes too long, or after `stop`.
        """
        recognition = self._running = _Recognition()
        try:
            self._recognize(recognition, waveform, language)
        except (EngineAuthenticationError, EngineServiceError):
            raise
        except Exception as error:
            # The text of the error can hold the key, so only its type is kept.
            raise EngineServiceError(f'The Azure Speech SDK failed with {type(error).__name__}') from None
        finally:
            self._running = None
        return recognition.segments

    def _recognize(self, recognition: _Recognition, waveform: Waveform, language: str) -> None:
        """Run one continuous recognition, and stop it on every way out."""
        import azure.cognitiveservices.speech as speechsdk

        config = speechsdk.SpeechConfig(subscription=self._credentials.key, region=self._credentials.region)
        config.speech_recognition_language = language
        stream = speechsdk.audio.PushAudioInputStream(
            stream_format=speechsdk.audio.AudioStreamFormat(
                samples_per_second=SAMPLE_RATE, bits_per_sample=16, channels=1,
            ),
        )
        recognizer = speechsdk.SpeechRecognizer(
            speech_config=config, audio_config=speechsdk.audio.AudioConfig(stream=stream),
        )
        recognizer.recognized.connect(recognition.recognized)
        recognizer.canceled.connect(recognition.canceled)
        recognizer.session_stopped.connect(recognition.stopped)
        timeout = max(self._minimum_timeout, TIMEOUT_FACTOR * waveform.size / SAMPLE_RATE)
        deadline = self._monotonic() + timeout
        self._require_not_stopping()
        try:
            recognizer.start_continuous_recognition()
            complete = self._write(stream, waveform, recognition)
            in_time = recognition.ended.wait(max(0.0, deadline - self._monotonic()))
        finally:
            self._end(recognizer, stream)
        self._require_not_stopping()
        if recognition.error_code in ('AuthenticationFailure', 'Forbidden'):
            raise EngineAuthenticationError('Azure Speech refused the key or the region')
        if recognition.error_code is not None:
            raise EngineServiceError(f'Azure Speech ended the recognition with {recognition.error_code}')
        if not in_time:
            raise EngineServiceError(f'Azure Speech did not finish within {timeout:.0f} seconds')
        if not complete:
            raise EngineServiceError('Azure Speech ended the recognition before it had all the audio')

    @staticmethod
    def _write(
        stream: speechsdk.audio.PushAudioInputStream, waveform: Waveform, recognition: _Recognition,
    ) -> bool:
        """Send the audio as 16-bit samples, and return whether all of it was sent."""
        for start in range(0, waveform.size, CHUNK_SAMPLES):
            if recognition.ended.is_set():
                return False
            chunk = np.clip(waveform[start:start + CHUNK_SAMPLES] * 32768.0, -32768, 32767)
            stream.write(chunk.astype('<i2').tobytes())
        stream.close()
        return True

    def _require_not_stopping(self) -> None:
        """Refuse to start, or to return a result, after `stop`."""
        if self._stopping.is_set():
            raise EngineServiceError('The recognition was stopped')

    @staticmethod
    def _end(recognizer: speechsdk.SpeechRecognizer, stream: speechsdk.audio.PushAudioInputStream) -> None:
        """Stop the recognition, also after a failed start. An error here must not hide the result or the cause."""
        with contextlib.suppress(Exception):
            stream.close()
        try:
            recognizer.stop_continuous_recognition()
        except Exception as error:
            logger.warning('Stopping the Azure recognition failed with %s', type(error).__name__)


class AzureSpeechAdapter:
    """The adapter for Azure Speech. It is never a fallback: a caller names its deployment (M6, M33)."""

    name = ENGINE
    repeatable = False
    """Azure bills each run, so an interrupted job is never repeated without the user."""

    def __init__(self, credentials: AzureCredentials | None) -> None:
        """Keep the credentials, or None if the deployment has none."""
        self._credentials = credentials

    def library_version(self) -> str | None:
        """Return the installed version of the Speech SDK, or None when it is not installed."""
        try:
            return importlib.metadata.version('azure-cognitiveservices-speech')
        except importlib.metadata.PackageNotFoundError:
            return None

    def supported_languages(self) -> frozenset[str]:
        """Return the supported locales."""
        return frozenset(LOCALES)

    def engine_language(self, tag: str) -> str | None:
        """Return the locale in Azure's spelling, or None for every other tag, such as a bare `en`."""
        return next((locale for locale in LOCALES if locale.lower() == tag.lower()), None)

    def accelerator_available(self) -> bool:
        """Return whether the SDK loads and the credentials are set. Nothing is sent to Azure."""
        try:
            import azure.cognitiveservices.speech  # noqa: F401
        except (ImportError, OSError):  # OSError: the native library is missing a dependency
            return False
        return self._credentials is not None

    def release(self) -> None:
        """Release nothing: no connection outlives a recognition."""

    def load(self, profile: Profile) -> AzureSpeechModel:
        """Return a model for the configured resource. This sends nothing.

        Raises:
            ValueError: If the profile is for another engine or has decoding settings, or without credentials.
        """
        if profile.engine != ENGINE:
            raise ValueError(f'Profile {profile.name} is for engine {profile.engine}, not {ENGINE}.')
        if profile.decoding:
            raise ValueError(f'Engine {ENGINE} accepts no decoding settings, but profile {profile.name} has '
                             f'{sorted(profile.decoding)}.')
        if self._credentials is None:
            raise ValueError(f'Engine {ENGINE} has no credentials')
        return AzureSpeechModel(self._credentials)
