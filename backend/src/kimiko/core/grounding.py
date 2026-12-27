"""Pure grounding & citation-validation helpers extracted from RequestOrchestrator."""

from __future__ import annotations

import re
from typing import Any

import structlog

logger = structlog.get_logger(__name__)

_CITATION_RE = re.compile(r"\[Source:\s*(.*?)\]")
_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9_-]+")


def validate_citations(response: str, results: list[Any]) -> str:
    """Remove fabricated ``[Source: ...]`` citations not present in ``results``."""
    valid_sources = {str(r.source).lower() for r in results}
    for r in results:
        meta_source = (getattr(r, "metadata", None) or {}).get("source")
        if isinstance(meta_source, str) and meta_source.strip():
            valid_sources.add(meta_source.lower().strip())
    if "fact_store" in valid_sources or "user_facts" in valid_sources:
        valid_sources.add("user facts")
    if "short_term" in valid_sources:
        valid_sources.add("memory")
    if "long_term" in valid_sources:
        valid_sources.add("long-term memory")

    def _replace(match: re.Match[str]) -> str:
        citation = match.group(1)
        if citation.lower().strip() in valid_sources:
            return match.group(0)
        logger.warning("fabricated_citation_detected", source=citation)
        return ""

    return _CITATION_RE.sub(_replace, response)


def lexical_grounding_score(response: str, results: list[Any]) -> float:
    """Compute fraction of distinctive answer tokens present in retrieved context."""
    if not response or not results:
        return 0.0
    context = " ".join(str(r.text) for r in results).lower()
    context_tokens = {t for t in _TOKEN_SPLIT_RE.split(context) if len(t) > 3}
    answer_tokens = {
        t for t in _TOKEN_SPLIT_RE.split(response.lower()) if len(t) > 3
    }
    if not answer_tokens or not context_tokens:
        return 0.0
    return len(answer_tokens & context_tokens) / len(answer_tokens)
