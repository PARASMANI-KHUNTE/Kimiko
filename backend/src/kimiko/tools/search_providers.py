"""Search provider abstraction — decoupled from specific search engines."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from typing import Any

import structlog

logger = structlog.get_logger(__name__)


class SearchResult(dict[str, Any]):
    """Standardized search result format."""
    title: str
    link: str
    snippet: str
    source: str


class SearchProvider(ABC):
    """Abstract base class for search providers (DuckDuckGo, SerpAPI, etc.)."""

    @abstractmethod
    async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        """Perform search and return standardized results."""
        pass


class DuckDuckGoProvider(SearchProvider):
    """Search provider using DuckDuckGo (no API key required)."""

    async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        from duckduckgo_search import DDGS

        try:
            logger.info("ddg_search_start", query=query, max_results=max_results)
            def _run_ddgs() -> list[dict[str, Any]]:
                with DDGS() as ddgs:
                    return list(ddgs.text(query, max_results=max_results))

            results = await asyncio.to_thread(_run_ddgs)

            formatted = []
            for r in results:
                formatted.append({
                    "title": r.get("title", ""),
                    "link": r.get("href", ""),
                    "snippet": r.get("body", ""),
                    "source": "DuckDuckGo",
                })

            logger.info("ddg_search_complete", results_count=len(formatted))
            return formatted
        except Exception as e:
            logger.error("ddg_search_failed", error=str(e))
            return []


class SerpApiProvider(SearchProvider):
    """Search provider using SerpAPI (requires API key)."""

    def __init__(self, api_key: str, timeout: float = 15.0) -> None:
        self.api_key = api_key
        self.timeout = timeout

    async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        if not self.api_key:
            logger.warning("serp_api_key_missing")
            return []

        import httpx

        try:
            logger.info("serp_api_search_start", query=query, max_results=max_results)
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(
                    "https://serpapi.com/search.json",
                    params={
                        "engine": "google",
                        "q": query,
                        "num": max_results,
                        "api_key": self.api_key,
                    },
                )
                resp.raise_for_status()
                payload = resp.json()

            organic = payload.get("organic_results", []) or []
            formatted: list[SearchResult] = []
            for item in organic[:max_results]:
                formatted.append(
                    SearchResult(
                        title=str(item.get("title", "")),
                        link=str(item.get("link", "")),
                        snippet=str(item.get("snippet", "")),
                        source="SerpAPI",
                    )
                )
            logger.info("serp_api_search_complete", results_count=len(formatted))
            return formatted
        except Exception as exc:
            logger.error("serp_api_search_failed", error=str(exc))
            return []
