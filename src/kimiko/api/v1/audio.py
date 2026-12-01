"""Audio API endpoints — speech-to-text (STT) and text-to-speech (TTS)."""

from __future__ import annotations

import io

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse

from kimiko.api.middleware.auth import verify_api_key
from kimiko.api.middleware.rate_limit import rate_limit_middleware
from kimiko.config import get_settings
from kimiko.services.voice_engine import VoiceEngine

router = APIRouter(prefix="/audio", tags=["multimodal"])
voice_engine = VoiceEngine()

# Read uploads incrementally so a large multipart body is never held twice in RAM.
READ_CHUNK_SIZE = 64 * 1024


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
    text: str,
    _auth: dict = Depends(verify_api_key),
    _rate: None = Depends(rate_limit_middleware),
) -> Response:
    """Synthesize text to speech using Piper (WAV stream)."""
    try:
        audio_iterator = voice_engine.synthesize(text)
        return StreamingResponse(audio_iterator, media_type="audio/wav")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Synthesis failed: {str(e)}")
