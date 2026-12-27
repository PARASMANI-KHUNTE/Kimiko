"""Audio API endpoints — speech-to-text (STT) and text-to-speech (TTS)."""

from __future__ import annotations

import io
from collections.abc import AsyncIterator

import structlog
from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.middleware.rate_limit import rate_limit_middleware
from kimiko.config import get_settings
from kimiko.services.voice_engine import VoiceEngine

router = APIRouter(prefix="/audio", tags=["multimodal"])
voice_engine = VoiceEngine()
logger = structlog.get_logger(__name__)

# Read uploads incrementally so a large multipart body is never held twice in RAM.
READ_CHUNK_SIZE = 64 * 1024


class SynthesizeRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=5000)


@router.post("/transcribe")
async def transcribe_audio(
    file: UploadFile = File(...),
    _auth: dict = Depends(verify_api_key),
    _rate: None = Depends(rate_limit_middleware),
) -> dict[str, str]:
    """Transcribe an uploaded audio file to text using Whisper."""
    if not (file.content_type or "").startswith("audio/"):
        raise HTTPException(status_code=400, detail="Invalid file type. Must be an audio file.")

    max_bytes = get_settings().audio_max_upload_bytes
    chunks: list[bytes] = []
    total = 0
    try:
        while chunk := await file.read(READ_CHUNK_SIZE):
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(
                    status_code=413,
                    detail=f"Audio file too large. Max {max_bytes} bytes.",
                )
            chunks.append(chunk)
    finally:
        await file.close()

    try:
        audio_stream = io.BytesIO(b"".join(chunks))
        text = await voice_engine.transcribe(audio_stream)
        return {"text": text, "status": "success"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Transcription failed: {str(e)}")


@router.post("/synthesize")
async def synthesize_speech(
    body: SynthesizeRequest,
    _auth: dict = Depends(verify_api_key),
    _rate: None = Depends(rate_limit_middleware),
) -> Response:
    """Synthesize text to speech using Piper (WAV stream)."""
    audio_iter = voice_engine.synthesize(body.text)
    try:
        first_chunk = await audio_iter.__anext__()
    except StopAsyncIteration as exc:
        raise HTTPException(
            status_code=503,
            detail="TTS produced no audio output.",
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Synthesis failed: {exc}") from exc

    async def _safe_stream() -> AsyncIterator[bytes]:
        yield first_chunk
        try:
            async for chunk in audio_iter:
                yield chunk
        except Exception as exc:
            logger.error("tts_stream_failed", error=str(exc))

    return StreamingResponse(_safe_stream(), media_type="audio/wav")
