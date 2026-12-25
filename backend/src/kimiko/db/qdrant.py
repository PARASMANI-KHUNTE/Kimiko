"""Qdrant vector database client and collection initialization."""

from __future__ import annotations

import asyncio

from qdrant_client import AsyncQdrantClient
from qdrant_client.models import (
    Distance,
    PayloadSchemaType,
    VectorParams,
)

from kimiko.config import get_settings

_client: AsyncQdrantClient | None = None
_client_lock = asyncio.Lock()


async def init_qdrant() -> AsyncQdrantClient:
    """Initialize the Qdrant client and ensure collection exists (idempotent)."""
    global _client
    if _client is not None:
        return _client

    async with _client_lock:
        if _client is not None:
            return _client
        settings = get_settings()
        client = AsyncQdrantClient(url=settings.qdrant_url)
        try:
            collections = await client.get_collections()
            collection_names = [c.name for c in collections.collections]

            if settings.qdrant_collection not in collection_names:
                await client.create_collection(
                    collection_name=settings.qdrant_collection,
                    vectors_config=VectorParams(
                        size=settings.vector_size,
                        distance=Distance.COSINE,
                    ),
                )

                # Create payload indexes for efficient filtering (concurrently).
                await asyncio.gather(
                    *[
                        client.create_payload_index(
                            collection_name=settings.qdrant_collection,
                            field_name=field_name,
                            field_schema=field_type,
                        )
                        for field_name, field_type in [
                            ("user_id", PayloadSchemaType.KEYWORD),
                            ("type", PayloadSchemaType.KEYWORD),
                            ("tags", PayloadSchemaType.KEYWORD),
                            ("timestamp", PayloadSchemaType.INTEGER),
                        ]
                    ]
                )
        except Exception:
            await client.close()
            raise

        _client = client
        return _client


async def close_qdrant() -> None:
    """Close the Qdrant client."""
    global _client
    if _client is not None:
        try:
            await _client.close()
        finally:
            _client = None
        _client = None


def get_qdrant() -> AsyncQdrantClient:
    """Get the Qdrant client instance."""
    if _client is None:
        raise RuntimeError("Qdrant not initialized. Call init_qdrant() first.")
    return _client
