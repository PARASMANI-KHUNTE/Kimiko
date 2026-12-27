"""Streaming-safe gzip compression helpers (#122)."""

from __future__ import annotations

import zlib
from collections.abc import AsyncIterator


def accepts_gzip(accept_encoding: str | None) -> bool:
    """Return True when the client advertises gzip support."""
    if not accept_encoding:
        return False
    return "gzip" in accept_encoding.lower()


def should_compress_payload(payload: bytes, min_bytes: int = 2048) -> bool:
    """Return True when payload size meets or exceeds the compression threshold."""
    return len(payload) >= max(0, min_bytes)


async def gzip_async_stream(
    chunks: AsyncIterator[str | bytes],
    *,
    min_bytes: int = 2048,
    level: int = 6,
) -> AsyncIterator[bytes]:
    """Compress an async stream with incremental gzip flushing (Z_SYNC_FLUSH)."""
    compressor = zlib.compressobj(level=level, wbits=16 + zlib.MAX_WBITS)
    emitted_compressed = False
    buffer = bytearray()

    async for item in chunks:
        raw = item.encode("utf-8") if isinstance(item, str) else item
        if not raw:
            continue
        if not emitted_compressed:
            buffer.extend(raw)
            if len(buffer) < min_bytes:
                continue
            compressed = compressor.compress(bytes(buffer)) + compressor.flush(zlib.Z_SYNC_FLUSH)
            buffer.clear()
            emitted_compressed = True
            if compressed:
                yield compressed
        else:
            compressed = compressor.compress(raw) + compressor.flush(zlib.Z_SYNC_FLUSH)
            if compressed:
                yield compressed

    if buffer:
        compressed = compressor.compress(bytes(buffer)) + compressor.flush(zlib.Z_FINISH)
        if compressed:
            yield compressed
    elif emitted_compressed:
        tail = compressor.flush(zlib.Z_FINISH)
        if tail:
            yield tail
