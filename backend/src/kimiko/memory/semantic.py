"""Semantic memory — Qdrant vector store with proper schema and payload indexes.

Collection: memories
Vector size: 768 (EmbeddingGemma 2 / nomic-embed-text)
Payload indexes: user_id, type, tags, timestamp
"""

from __future__ import annotations

import time
import uuid
from typing import Any

import structlog
from qdrant_client.models import (
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
)

from kimiko.config import get_settings
from kimiko.core.observability import VECTOR_SEARCH_DURATION
from kimiko.db.qdrant import get_qdrant
from kimiko.services.embedding import get_embedding_service

logger = structlog.get_logger(__name__)


class SemanticMemory:
    """Qdrant-backed vector memory with embedding generation."""

    async def index(
        self,
        text: str,
        user_id: str,
        tags: list[str] | None = None,
        memory_type: str = "general",
        importance: float = 0.5,
        metadata: dict | None = None,
        request_id: str | None = None,
    ) -> str:
        """Embed text and store in Qdrant. Returns the point ID."""
        settings = get_settings()
        embedding_service = get_embedding_service()
        qdrant = get_qdrant()

        # Generate embedding
        vector = await embedding_service.embed(text)

        # Create point
        point_id = str(uuid.uuid4())
        base_metadata = metadata or {}
        event_timestamp = (
            base_metadata.get("timestamp")
            or base_metadata.get("created_timestamp")
            or time.time()
        )

        payload = {
            "user_id": user_id,
            "text": text,
            "tags": tags or [],
            "type": memory_type,
            "importance": importance,
            "timestamp": event_timestamp,
            **base_metadata,
        }

        await qdrant.upsert(
            collection_name=settings.qdrant_collection,
            points=[
                PointStruct(
                    id=point_id,
                    vector=vector,
                    payload=payload,
                )
            ],
        )

        logger.info(
            "semantic_memory_indexed",
            point_id=point_id,
            user_id=user_id,
            memory_type=memory_type,
            request_id=request_id,
        )
        return point_id

    async def index_many(
        self,
        texts: list[str],
        user_id: str,
        *,
        tags: list[str] | None = None,
        memory_type: str = "general",
        importance: float = 0.5,
        metadata: list[dict] | None = None,
        request_id: str | None = None,
    ) -> list[str]:
        """Embed and upsert many texts with one embed call and one upsert.

        Used by document ingestion, where the per-chunk round-trip pattern made
        large files dramatically slower than necessary.
        """
        if not texts:
            return []

        settings = get_settings()
        embedding_service = get_embedding_service()
        qdrant = get_qdrant()

        vectors = await embedding_service.embed_batch(texts)
        now = time.time()

        points: list[PointStruct] = []
        point_ids: list[str] = []
        for i, (text, vector) in enumerate(zip(texts, vectors)):
            base_metadata = metadata[i] if metadata and i < len(metadata) else {}
            point_id = str(uuid.uuid4())
            point_ids.append(point_id)
            event_timestamp = (
                base_metadata.get("timestamp")
                or base_metadata.get("created_timestamp")
                or now
            )
            points.append(
                PointStruct(
                    id=point_id,
                    vector=vector,
                    payload={
                        "user_id": user_id,
                        "text": text,
                        "tags": tags or [],
                        "type": memory_type,
                        "importance": importance,
                        "timestamp": event_timestamp,
                        **base_metadata,
                    },
                )
            )

        batch_size = 256
        for i in range(0, len(points), batch_size):
            await qdrant.upsert(
                collection_name=settings.qdrant_collection,
                points=points[i : i + batch_size],
            )

        logger.info(
            "semantic_memory_batch_indexed",
            count=len(points),
            user_id=user_id,
            memory_type=memory_type,
            request_id=request_id,
        )
        return point_ids

    async def search(
        self,
        query: str,
        user_id: str | None = None,
        top_k: int = 5,
        score_threshold: float = 0.3,
        request_id: str | None = None,
    ) -> list[dict]:
        """Semantic search — returns ranked results with scores.

        Returns list of dicts with: text, score, metadata (tags, type, timestamp).
        """
        settings = get_settings()
        embedding_service = get_embedding_service()
        qdrant = get_qdrant()

        # Generate query embedding
        query_vector = await embedding_service.embed(query)

        # Build filter
        search_filter = None
        if user_id:
            search_filter = Filter(
                must=[
                    FieldCondition(
                        key="user_id",
                        match=MatchValue(value=user_id),
                    )
                ]
            )

        # Search
        with VECTOR_SEARCH_DURATION.time():
            results = await qdrant.query_points(
                collection_name=settings.qdrant_collection,
                query=query_vector,
                query_filter=search_filter,
                limit=top_k,
                score_threshold=score_threshold,
            )

        # Format results
        formatted = []
        for hit in results.points:
            formatted.append({
                "text": hit.payload.get("text", ""),
                "score": hit.score,
                "source": "semantic",
                "metadata": {
                    "tags": hit.payload.get("tags", []),
                    "type": hit.payload.get("type", "general"),
                    "timestamp": hit.payload.get("timestamp", 0),
                    "created_timestamp": hit.payload.get("created_timestamp"),
                    "user_id": hit.payload.get("user_id", ""),
                    "importance": hit.payload.get("importance", 0.5),
                    "source": hit.payload.get("source"),
                    "memory_id": hit.payload.get("memory_id"),
                },
                "point_id": hit.id,
            })

        logger.debug(
            "semantic_search_complete",
            query_preview=query[:50],
            results_count=len(formatted),
            top_score=formatted[0]["score"] if formatted else 0,
            request_id=request_id,
        )

        return formatted

    async def _scroll_user_documents(
        self,
        user_id: str,
        document_name: str | None = None,
        with_payload: bool = True,
    ) -> list[Any]:
        """Scroll all Qdrant points for document chunks owned by ``user_id``."""
        settings = get_settings()
        qdrant = get_qdrant()
        conditions = [
            FieldCondition(key="user_id", match=MatchValue(value=user_id)),
            FieldCondition(key="type", match=MatchValue(value="document")),
        ]
        if document_name is not None:
            conditions.append(
                FieldCondition(key="source", match=MatchValue(value=document_name))
            )

        collected: list[Any] = []
        offset = None
        while True:
            records, offset = await qdrant.scroll(
                collection_name=settings.qdrant_collection,
                scroll_filter=Filter(must=conditions),
                limit=500,
                offset=offset,
                with_payload=with_payload,
                with_vectors=False,
            )
            collected.extend(records)
            if offset is None:
                break
        return collected

    async def list_documents(self, user_id: str) -> list[dict]:
        """Aggregate indexed document chunks per document name for a user."""
        records = await self._scroll_user_documents(
            user_id=user_id, with_payload=["source", "tags", "timestamp"]
        )
        grouped: dict[str, dict] = {}
        for point in records:
            payload = point.payload or {}
            doc_name = payload.get("source") or "unnamed"
            entry = grouped.setdefault(
                doc_name,
                {
                    "document_name": doc_name,
                    "chunk_count": 0,
                    "tags": set(),
                    "uploaded_at": None,
                },
            )
            entry["chunk_count"] += 1
            for tag in payload.get("tags") or []:
                if tag not in ("document", doc_name):
                    entry["tags"].add(tag)
            ts = payload.get("timestamp")
            if isinstance(ts, (int, float)) and (
                entry["uploaded_at"] is None or ts > entry["uploaded_at"]
            ):
                entry["uploaded_at"] = ts

        docs = [
            {
                "document_name": item["document_name"],
                "chunk_count": item["chunk_count"],
                "tags": sorted(item["tags"]),
                "uploaded_at": item["uploaded_at"],
            }
            for item in grouped.values()
        ]
        docs.sort(key=lambda d: d["uploaded_at"] or 0, reverse=True)
        return docs

    async def delete_document(self, user_id: str, document_name: str) -> int:
        """Delete all Qdrant chunks belonging to ``document_name`` for ``user_id``."""
        records = await self._scroll_user_documents(
            user_id=user_id, document_name=document_name, with_payload=False
        )
        point_ids = [str(point.id) for point in records]
        if not point_ids:
            return 0

        settings = get_settings()
        qdrant = get_qdrant()
        await qdrant.delete(
            collection_name=settings.qdrant_collection,
            points_selector=point_ids,
        )
        logger.info(
            "document_deleted",
            user_id=user_id,
            document_name=document_name,
            chunks_deleted=len(point_ids),
        )
        return len(point_ids)

    async def delete(self, point_id: str) -> None:
        """Delete a vector point by ID."""
        settings = get_settings()
        qdrant = get_qdrant()
        await qdrant.delete(
            collection_name=settings.qdrant_collection,
            points_selector=[point_id],
        )
        logger.info("semantic_memory_deleted", point_id=point_id)
