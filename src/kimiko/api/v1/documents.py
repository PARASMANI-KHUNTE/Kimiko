"""Document endpoint — upload, list, and delete ingested RAG documents."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from typing import Any

import structlog
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from kimiko.api.deps import get_orchestrator
from kimiko.api.middleware.auth import authorize_user_id, verify_api_key
from kimiko.core.orchestrator import RequestOrchestrator
from kimiko.models.schemas import DocumentIngestResponse

router = APIRouter(prefix="/documents", tags=["documents"])

logger = structlog.get_logger(__name__)


def _safe_display_name(filename: str | None) -> str:
    """Keep a readable name for metadata without trusting client path components."""
    name = os.path.basename(filename or "upload")
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name).strip(" .")
    return name[:128] or "upload"


@router.get("")
async def list_documents(
    user_id: str = "default",
    orchestrator: RequestOrchestrator = Depends(get_orchestrator),
    auth: dict = Depends(verify_api_key),
) -> dict[str, Any]:
    """List ingested documents and chunk counts for a user."""
    resolved = authorize_user_id(auth, user_id)
    try:
        docs = await orchestrator.document_engine.list_documents(resolved)
        return {"documents": docs}
    except Exception as e:
        logger.warning("document_list_failed", error=str(e))
        return {"documents": []}


@router.delete("/{document_name}")
async def delete_document(
    document_name: str,
    user_id: str = "default",
    orchestrator: RequestOrchestrator = Depends(get_orchestrator),
    auth: dict = Depends(verify_api_key),
) -> dict[str, Any]:
    """Delete all indexed chunks for a document."""
    resolved = authorize_user_id(auth, user_id)
    deleted = await orchestrator.document_engine.delete_document(resolved, document_name)
    if deleted == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document '{document_name}' not found.",
        )
    return {
        "status": "deleted",
        "document_name": document_name,
        "chunks_deleted": deleted,
    }


@router.post("/upload", response_model=DocumentIngestResponse)
async def upload_document(
    user_id: str = Form(...),
    file: UploadFile = File(...),
    tags: str | None = Form(None),  # Comma-separated tags
    orchestrator: RequestOrchestrator = Depends(get_orchestrator),
    auth: dict = Depends(verify_api_key),
) -> DocumentIngestResponse:
    """Upload and ingest a document (PDF, Markdown, Text).

    The document will be chunked and indexed in semantic memory.
    """
    effective_user_id = authorize_user_id(auth, user_id)
    logger.info("document_upload_received", filename=file.filename, user_id=effective_user_id)

    # Check extension
    ext = os.path.splitext(_safe_display_name(file.filename))[1].lower()
    if ext not in [".pdf", ".md", ".markdown", ".txt"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type: {ext}. Supported: PDF, MD, TXT."
        )

    # The client filename is metadata only. The on-disk path is always
    # server-generated inside the system temp directory.
    document_name = _safe_display_name(file.filename)
    handle, temp_path = tempfile.mkstemp(prefix="kimiko-upload-", suffix=ext)
    os.close(handle)

    try:
        with open(temp_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        # Parse tags
        tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else []

        # Ingest
        result = await orchestrator.document_engine.ingest(
            path=temp_path,
            user_id=effective_user_id,
            tags=tag_list,
            document_name=document_name,
        )

        if result.get("status") == "error":
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=result.get("message")
            )

        return DocumentIngestResponse(
            status="success",
            document_name=result.get("document_name", document_name),
            chunks_indexed=result.get("chunks_indexed", 0)
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("document_upload_failed", error=str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Upload failed: {str(e)}"
        )
    finally:
        # Cleanup
        if os.path.exists(temp_path):
            os.remove(temp_path)
