"""The transcription pipeline that the worker and the benchmark both run (DESIGN 5.5, 7.3).

It covers DESIGN 5.5 steps 4 to 8: decoding, the model load, transcription, rejection and SRT
serialization. It takes a model loader rather than a model, so that decoding comes before the load
(decision M25). The worker loads a profile only if it is not resident, and the benchmark's loader
returns its resident model. It never touches staging. The worker publishes the returned text, and
the benchmark writes it to a result set.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from media_transcriber.audio import SAMPLE_RATE, DecoderGroup, decode_waveform
from media_transcriber.engine import TranscriptionModel
from media_transcriber.rejection import reject_bad_segments
from media_transcriber.srt import segments_to_srt

__all__ = ['NoSpeechError', 'PipelineResult', 'run_pipeline']


class NoSpeechError(RuntimeError):
    """The engine produced no text, so there is nothing to publish (M35)."""

    def __init__(self) -> None:
        """Give the one message that every caller shows."""
        super().__init__('no speech found')


@dataclass(frozen=True)
class PipelineResult:
    """The outcome of one successful pipeline run.

    Attributes:
        srt_text: The complete SRT text.
        segment_count: How many segments the engine produced, before cues were merged.
        audio_seconds: The duration of the decoded waveform.
        decoding_seconds: Time spent decoding the media file.
        load_seconds: Time spent in the model loader.
        transcription_seconds: Time spent producing and consuming every segment. The rejection
            check is included, because it runs while the lazy segments are consumed.
        serialization_seconds: Time spent turning the segments into SRT text.
    """

    srt_text: str
    segment_count: int
    audio_seconds: float
    decoding_seconds: float
    load_seconds: float
    transcription_seconds: float
    serialization_seconds: float


def _no_checkpoint() -> None:
    """Accept every decoding chunk; the default when the caller needs no checks."""


def run_pipeline(
    media: Path,
    load_model: Callable[[], TranscriptionModel],
    language: str,
    checkpoint: Callable[[], None] = _no_checkpoint,
    clock: Callable[[], float] = time.perf_counter,
    decoders: DecoderGroup | None = None,
) -> PipelineResult:
    """Decode a media file, load the model, transcribe, apply the rejection policy and serialize.

    The loader runs only after decoding has succeeded, so a file that fails to decode, or decodes
    to no samples, causes no model work (DESIGN 5.5 steps 4 and 5). Every segment is consumed, and
    the rejection check has passed, before serialization starts, so a rejected run produces no SRT
    text (DESIGN 5.5 steps 6 and 7).

    Args:
        media: The media file to decode.
        load_model: Returns the loaded model. Called once, after decoding.
        language: The engine's language code for the source language.
        checkpoint: Called between chunks of decoded audio, as `decode_waveform` describes.
        clock: A monotonic clock in seconds, for the stage timings.
        decoders: Optional decoder group that tracks running ffmpeg children for a service runtime.

    Returns:
        The SRT text, the counts and the timings.

    Raises:
        DecodingError: If ffmpeg fails.
        EmptyAudioError: If the media file decodes to no samples. No model work has started.
        RejectedTranscriptionError: If a segment of a model that hallucinates contains a rejected substring (M36).
        NoSpeechError: If no segment holds any text. An empty SRT would look like finished work (M35).
        Exception: Whatever `checkpoint`, `load_model` or the model raises, unchanged.
    """
    started = clock()
    waveform = decode_waveform(media, checkpoint, decoders)
    decoded = clock()
    model = load_model()
    loaded = clock()
    produced = model.transcribe(waveform, language)
    segments = list(reject_bad_segments(produced) if model.hallucinates else produced)
    transcribed = clock()
    srt_text = segments_to_srt(segments)
    serialized = clock()
    if not srt_text:
        raise NoSpeechError
    return PipelineResult(
        srt_text=srt_text,
        segment_count=len(segments),
        audio_seconds=waveform.size / SAMPLE_RATE,
        decoding_seconds=decoded - started,
        load_seconds=loaded - decoded,
        transcription_seconds=transcribed - loaded,
        serialization_seconds=serialized - transcribed,
    )
