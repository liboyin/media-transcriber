from collections.abc import Callable
from enum import Enum

from . import audio as audio

class CancellationReason(Enum):
    Error = 1
    EndOfStream = 2

class CancellationErrorCode(Enum):
    NoError = 0
    AuthenticationFailure = 1

class CancellationDetails:
    @property
    def reason(self) -> CancellationReason: ...
    @property
    def code(self) -> CancellationErrorCode: ...

class SpeechRecognitionResult:
    @property
    def text(self) -> str: ...
    @property
    def offset(self) -> int: ...
    @property
    def duration(self) -> int: ...

class SpeechRecognitionEventArgs:
    @property
    def result(self) -> SpeechRecognitionResult: ...

class SpeechRecognitionCanceledEventArgs(SpeechRecognitionEventArgs):
    @property
    def cancellation_details(self) -> CancellationDetails: ...

class EventSignal[T]:
    def connect(self, callback: Callable[[T], None]) -> None: ...

class SpeechConfig:
    speech_recognition_language: str
    def __init__(self, subscription: str, region: str) -> None: ...

class SpeechRecognizer:
    def __init__(self, speech_config: SpeechConfig, audio_config: audio.AudioConfig) -> None: ...
    @property
    def recognized(self) -> EventSignal[SpeechRecognitionEventArgs]: ...
    @property
    def canceled(self) -> EventSignal[SpeechRecognitionCanceledEventArgs]: ...
    @property
    def session_stopped(self) -> EventSignal[object]: ...
    def start_continuous_recognition(self) -> None: ...
    def stop_continuous_recognition(self) -> None: ...
