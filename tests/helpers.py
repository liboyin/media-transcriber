"""Shared synthetic-WAV and bounded-polling helpers for tests."""

import threading
import time
import wave
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np
import numpy.typing as npt

from media_transcriber.audio import SAMPLE_RATE


def write_wav(
    path: Path, samples: Sequence[int] | npt.NDArray[np.int16], rate: int = SAMPLE_RATE,
) -> Path:
    """Write mono 16-bit PCM samples as a WAV file and return `path`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.asarray(samples, dtype='<i2').tobytes()
    with wave.open(str(path), 'wb') as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(pcm)
    return path


def write_constant_wav(
    path: Path, count: int = 1600, amplitude: int = 1000, rate: int = SAMPLE_RATE,
) -> Path:
    """Write `count` mono 16-bit PCM samples of `amplitude` as a WAV file and return `path`."""
    return write_wav(path, np.full(count, amplitude, dtype='<i2'), rate=rate)


def wait_until(
    condition: Callable[[], bool], description: str, timeout: float = 10.0, poll: float = 0.01,
) -> None:
    """Poll `condition` until it holds, failing with `AssertionError` after `timeout` seconds."""
    pause = threading.Event()
    deadline = time.perf_counter() + timeout
    while not condition():
        if time.perf_counter() >= deadline:
            assert condition(), f'timed out waiting for {description}'
            return
        pause.wait(poll)
