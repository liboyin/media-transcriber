"""A fake of the Azure Speech SDK, for tests that must never load the real one.

The real SDK is native code that opens its own connections, so the network guard cannot stop it, and each
recognition costs money. The fake offers only what `azure_speech_adapter` uses. By default it finishes as the real
service does: after the end of the audio, it reports the results, the end of the stream and the end of the session.
"""

import sys
import types
from collections.abc import Callable
from typing import Any

import pytest

PACKAGES = ('azure', 'azure.cognitiveservices', 'azure.cognitiveservices.speech')


class Signal:
    """An event of the SDK."""

    def __init__(self) -> None:
        """Start without a callback."""
        self._callbacks: list[Callable[[Any], None]] = []

    def connect(self, callback: Callable[[Any], None]) -> None:
        """Add a callback."""
        self._callbacks.append(callback)

    def fire(self, event: object = None) -> None:
        """Call every callback."""
        for callback in self._callbacks:
            callback(event)


class FakeSpeechSdk:
    """The scripted service behind the fake modules.

    Attributes:
        results: The final results, each as its offset and duration in ticks and its text.
        error_code: The name of the error code with which the service ends the recognition, or None.
        error_details: The text that the service sends with it.
        silent: Whether the service never ends the recognition.
        on_start: Called when a recognition starts, with its recognizer.
        start_error: Raised when a recognition starts.
        write_error: Raised when audio is written.
        stop_error: Raised when a recognition stops.
        calls: What the code under test did, in order: `start`, `write`, `close` and `stop`.
        audio: Each chunk that was written.
        keys: Every key that a configuration received.
        configs: Every configuration.
        formats: The format of every stream.
    """

    def __init__(self) -> None:
        """Script a service that recognizes nothing."""
        self.results: list[tuple[int, int, str]] = []
        self.error_code: str | None = None
        self.error_details = ''
        self.silent = False
        self.on_start: Callable[[Any], None] = lambda recognizer: None
        self.start_error: Exception | None = None
        self.write_error: Exception | None = None
        self.stop_error: Exception | None = None
        self.calls: list[str] = []
        self.audio: list[bytes] = []
        self.keys: set[str] = set()
        self.configs: list[Any] = []
        self.formats: list[dict[str, int]] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Put the fake modules where `import` finds them."""
        sdk = self

        class SpeechConfig:
            speech_recognition_language = ''

            def __init__(self, subscription: str, region: str) -> None:
                self.region = region
                sdk.keys.add(subscription)
                sdk.configs.append(self)

        class PushAudioInputStream:
            def __init__(self, stream_format: dict[str, int]) -> None:
                sdk.formats.append(stream_format)
                self.closed = False
                self.on_close: Callable[[], None] = lambda: None

            def write(self, buffer: bytes) -> None:
                assert not self.closed
                sdk.calls.append('write')
                if sdk.write_error is not None:
                    raise sdk.write_error
                sdk.audio.append(buffer)

            def close(self) -> None:
                if not self.closed:
                    self.closed = True
                    sdk.calls.append('close')
                    self.on_close()

        class AudioConfig:
            def __init__(self, stream: PushAudioInputStream) -> None:
                self.stream = stream

        class SpeechRecognizer:
            def __init__(self, speech_config: SpeechConfig, audio_config: AudioConfig) -> None:
                self.recognized, self.canceled, self.session_stopped = Signal(), Signal(), Signal()
                self._stream = audio_config.stream

            def start_continuous_recognition(self) -> None:
                sdk.calls.append('start')
                if sdk.start_error is not None:
                    raise sdk.start_error
                self._stream.on_close = self._finish
                sdk.on_start(self)

            def stop_continuous_recognition(self) -> None:
                sdk.calls.append('stop')
                if sdk.stop_error is not None:
                    raise sdk.stop_error

            def _finish(self) -> None:
                if sdk.silent:
                    return
                for offset, duration, text in sdk.results:
                    result = types.SimpleNamespace(offset=offset, duration=duration, text=text)
                    self.recognized.fire(types.SimpleNamespace(result=result))
                reason = 'EndOfStream' if sdk.error_code is None else 'Error'
                self.canceled.fire(types.SimpleNamespace(cancellation_details=types.SimpleNamespace(
                    reason=types.SimpleNamespace(name=reason),
                    code=types.SimpleNamespace(name=sdk.error_code or 'NoError'), error_details=sdk.error_details,
                )))
                self.session_stopped.fire()

        modules = {name: types.ModuleType(name) for name in PACKAGES}
        speech = modules[PACKAGES[-1]]
        speech.SpeechConfig, speech.SpeechRecognizer = SpeechConfig, SpeechRecognizer  # type: ignore[attr-defined]
        speech.audio = types.SimpleNamespace(  # type: ignore[attr-defined]
            PushAudioInputStream=PushAudioInputStream, AudioConfig=AudioConfig,
            AudioStreamFormat=lambda **options: options,
        )
        modules['azure'].cognitiveservices = modules['azure.cognitiveservices']  # type: ignore[attr-defined]
        modules['azure.cognitiveservices'].speech = speech  # type: ignore[attr-defined]
        for name, module in modules.items():
            monkeypatch.setitem(sys.modules, name, module)
