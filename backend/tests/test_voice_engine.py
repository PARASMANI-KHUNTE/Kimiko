"""Unit tests for VoiceEngine Piper TTS synthesis and bounded VAD streaming STT."""

from __future__ import annotations

import io
import struct
import wave
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from kimiko.services.voice_engine import VoiceEngine, _pcm16_rms


class _FakePiperVoice:
    def synthesize(self, text: str, wav_file: wave.Wave_write) -> None:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(16000)
        wav_file.writeframes(b"\x01\x00" * 160)


class TestVoiceEngine:
    async def test_synthesize_streams_valid_wav_chunks(self):
        fake_piper_cls = MagicMock()
        fake_piper_cls.load.return_value = _FakePiperVoice()

        with patch("kimiko.services.voice_engine.PiperVoice", fake_piper_cls):
            engine = VoiceEngine(tts_model_path="/models/en_US-lessac-medium.onnx")
            chunks = [chunk async for chunk in engine.synthesize("Hello Kimiko")]

        raw_wav = b"".join(chunks)
        assert raw_wav.startswith(b"RIFF")
        assert b"WAVE" in raw_wav[:16]
        with wave.open(io.BytesIO(raw_wav), "rb") as wf:
            assert wf.getnchannels() == 1
            assert wf.getframerate() == 16000
            assert wf.getnframes() == 160

    async def test_synthesize_raises_when_piper_unavailable(self):
        with patch("kimiko.services.voice_engine.PiperVoice", None):
            engine = VoiceEngine(tts_model_path="/models/voice.onnx")
            with pytest.raises(RuntimeError, match="piper-tts"):
                async for _ in engine.synthesize("Hello"):
                    pass

    async def test_transcribe_stream_enforces_max_buffer_bytes(self):
        engine = VoiceEngine()
        engine.transcribe = AsyncMock(return_value="ok")  # type: ignore[method-assign]

        async def _oversized():
            yield b"\x00\x00" * 100
            yield b"\x00\x00" * 100

        with pytest.raises(ValueError, match="maximum buffer size"):
            async for _ in engine.transcribe_stream(_oversized(), max_buffer_bytes=128):
                pass

    async def test_transcribe_stream_vad_flushes_on_silence_and_end(self):
        engine = VoiceEngine()
        engine.transcribe = AsyncMock(side_effect=["first segment", "second segment"])  # type: ignore[method-assign]

        loud = struct.pack("<8h", *([1500] * 8))
        quiet = struct.pack("<8h", *([10] * 8))

        assert _pcm16_rms(loud) >= 200.0
        assert _pcm16_rms(quiet) < 200.0

        async def _stream():
            yield loud
            yield quiet
            yield quiet
            yield quiet
            yield loud

        results = [
            text
            async for text in engine.transcribe_stream(
                _stream(),
                max_buffer_bytes=1024 * 1024,
                silence_threshold=200.0,
                silence_chunks_to_flush=3,
            )
        ]
        assert results == ["first segment", "second segment"]

    async def test_transcribe_keeps_model_warm_and_unloads_after_idle_ttl(self):
        import time

        fake_model = MagicMock()
        fake_model.transcribe.return_value = (
            [MagicMock(text="hello")],
            MagicMock(language="en", language_probability=0.99),
        )
        fake_cls = MagicMock(return_value=fake_model)

        with patch("kimiko.services.voice_engine.WhisperModel", fake_cls):
            engine = VoiceEngine(idle_ttl_seconds=0.15)
            out1 = await engine.transcribe(io.BytesIO(b"wav1"))
            assert engine._stt_model is fake_model
            out2 = await engine.transcribe(io.BytesIO(b"wav2"))
            assert out1 == "hello" and out2 == "hello"
            assert fake_cls.call_count == 1
            time.sleep(0.3)
            assert engine._stt_model is None
