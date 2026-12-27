"""Voice engine — speech-to-text (Whisper) and text-to-speech (Piper)."""

from __future__ import annotations

import asyncio
import gc
import io
import math
import os
import struct
import threading
import wave
from collections.abc import AsyncIterator
from typing import Any, BinaryIO

import structlog

from kimiko.config import get_settings

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None  # type: ignore[assignment,misc]

try:
    from piper.voice import PiperVoice
except ImportError:
    PiperVoice = None  # type: ignore[assignment,misc]

logger = structlog.get_logger(__name__)

_TTS_CHUNK_SIZE = 16 * 1024


def _pcm16_rms(chunk: bytes) -> float:
    """Compute RMS amplitude for 16-bit little-endian PCM bytes."""
    usable = len(chunk) - (len(chunk) % 2)
    if usable <= 0:
        return 0.0
    samples = struct.unpack(f"<{usable // 2}h", chunk[:usable])
    mean_sq = sum(s * s for s in samples) / len(samples)
    return math.sqrt(mean_sq)


class VoiceEngine:
    """Handles STT via Whisper and TTS via Piper."""

    def __init__(
        self,
        stt_model_size: str | None = None,
        device: str | None = None,
        compute_type: str | None = None,
        tts_model_path: str | None = None,
        idle_ttl_seconds: float | None = None,
    ) -> None:
        settings = get_settings()
        self.stt_model_size = stt_model_size or settings.whisper_model_size
        self.device = device or settings.whisper_device
        self.compute_type = compute_type or settings.whisper_compute_type
        self.tts_model_path = (
            tts_model_path
            or settings.piper_model_path
            or os.environ.get("KIMIKO_PIPER_MODEL_PATH")
        )
        self.idle_ttl_seconds = (
            settings.whisper_idle_ttl_seconds
            if idle_ttl_seconds is None
            else idle_ttl_seconds
        )
        self._stt_model: WhisperModel | None = None
        self._stt_lock = asyncio.Lock()
        self._stt_model_lock = threading.Lock()
        self._idle_timer: threading.Timer | None = None
        self._tts_voice: Any = None
        self._tts_lock = asyncio.Lock()
        self._tts_model_lock = threading.Lock()

    def _cancel_idle_timer(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _schedule_idle_unload(self) -> None:
        self._cancel_idle_timer()
        if self.idle_ttl_seconds <= 0:
            return
        timer = threading.Timer(self.idle_ttl_seconds, self.unload_stt)
        timer.daemon = True
        self._idle_timer = timer
        timer.start()

    def unload_stt(self) -> None:
        """Unload the cached Whisper model and free associated memory."""
        with self._stt_model_lock:
            self._cancel_idle_timer()
            if self._stt_model is not None:
                self._stt_model = None
                gc.collect()
                logger.info("whisper_model_unloaded")

    def _get_stt_model(self) -> WhisperModel:
        with self._stt_model_lock:
            self._cancel_idle_timer()
            if self._stt_model is None:
                if WhisperModel is None:
                    raise RuntimeError(
                        "faster-whisper is required for speech-to-text; install with `pip install faster-whisper`."
                    )
                logger.info("loading_whisper_model", size=self.stt_model_size)
                self._stt_model = WhisperModel(
                    self.stt_model_size,
                    device=self.device,
                    compute_type=self.compute_type,
                )
            return self._stt_model

    def _get_tts_voice(self) -> Any:
        with self._tts_model_lock:
            if self._tts_voice is None:
                if PiperVoice is None:
                    raise RuntimeError(
                        "piper-tts is required for text-to-speech; install with `pip install piper-tts`."
                    )
                if not self.tts_model_path:
                    raise RuntimeError(
                        "KIMIKO_PIPER_MODEL_PATH must point to a Piper .onnx voice model."
                    )
                logger.info("loading_piper_voice", model_path=self.tts_model_path)
                self._tts_voice = PiperVoice.load(self.tts_model_path)
            return self._tts_voice

    def unload_tts(self) -> None:
        """Unload the cached Piper TTS voice."""
        with self._tts_model_lock:
            if self._tts_voice is not None:
                self._tts_voice = None
                gc.collect()
                logger.info("piper_voice_unloaded")

    def close(self) -> None:
        """Release cached STT/TTS models and cancel pending idle timers."""
        self.unload_stt()
        self.unload_tts()

    def _transcribe_sync(self, audio_data: BinaryIO) -> str:
        """Run synchronous Whisper transcription and schedule idle-TTL unload."""
        model = self._get_stt_model()
        try:
            segments, info = model.transcribe(audio_data, beam_size=5)
            text = " ".join(segment.text for segment in segments)
            logger.info(
                "transcription_complete",
                language=info.language,
                probability=info.language_probability,
            )
            return text.strip()
        finally:
            with self._stt_model_lock:
                self._schedule_idle_unload()

    async def transcribe(self, audio_data: BinaryIO) -> str:
        """Transcribe audio data to text off the event loop."""
        async with self._stt_lock:
            return await asyncio.to_thread(self._transcribe_sync, audio_data)

    def _synthesize_sync(self, text: str) -> bytes:
        """Run synchronous Piper TTS synthesis into an in-memory WAV buffer."""
        voice = self._get_tts_voice()
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav_file:
            voice.synthesize(text, wav_file)
        return buf.getvalue()

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        """Synthesize text to speech using Piper.

        Yields valid WAV audio bytes in chunks off the event loop.
        """
        logger.info("synthesizing_speech", text=text[:50])
        async with self._tts_lock:
            wav_bytes = await asyncio.to_thread(self._synthesize_sync, text)

        for offset in range(0, len(wav_bytes), _TTS_CHUNK_SIZE):
            yield wav_bytes[offset : offset + _TTS_CHUNK_SIZE]

    async def transcribe_stream(
        self,
        audio_generator: AsyncIterator[bytes],
        *,
        max_buffer_bytes: int | None = None,
        silence_threshold: float = 200.0,
        silence_chunks_to_flush: int = 3,
    ) -> AsyncIterator[str]:
        """Stream transcription with bounded buffering and energy-based VAD."""
        limit = max_buffer_bytes if max_buffer_bytes is not None else get_settings().audio_max_upload_bytes
        buffer = io.BytesIO()
        buffered_bytes = 0
        speech_active = False
        silent_chunks = 0

        async for chunk in audio_generator:
            if not chunk:
                continue
            buffered_bytes += len(chunk)
            if buffered_bytes > limit:
                raise ValueError(f"Audio stream exceeds maximum buffer size ({limit} bytes).")
            buffer.write(chunk)

            energy = _pcm16_rms(chunk)
            if energy >= silence_threshold:
                speech_active = True
                silent_chunks = 0
            elif speech_active:
                silent_chunks += 1
                if silent_chunks >= silence_chunks_to_flush:
                    buffer.seek(0)
                    text = await self.transcribe(buffer)
                    if text:
                        yield text
                    buffer = io.BytesIO()
                    buffered_bytes = 0
                    speech_active = False
                    silent_chunks = 0

        if buffered_bytes > 0:
            buffer.seek(0)
            text = await self.transcribe(buffer)
            if text:
                yield text
