"""Retrieval ranking — hybrid scoring for memory/document results (Fix #1 review round 2).

score = semantic_similarity × 0.7 + recency_score × 0.2 + tag_match × 0.1
"""

from __future__ import annotations

import time

import structlog

logger = structlog.get_logger(__name__)

# ── Weights (Fix #3 review round 3) ──
SEMANTIC_WEIGHT = 0.55
RECENCY_WEIGHT = 0.2
TAG_MATCH_WEIGHT = 0.1
IMPORTANCE_WEIGHT = 0.1
FACT_CONFIDENCE_WEIGHT = 0.05

# How quickly recency decays (seconds). Memories older than this get score ~0.
RECENCY_DECAY_SECONDS = 7 * 24 * 3600  # 7 days


class RetrievalRanker:
    """Hybrid ranker combining semantic similarity, recency, and tag matching."""

    def __init__(
        self,
        semantic_weight: float = SEMANTIC_WEIGHT,
        recency_weight: float = RECENCY_WEIGHT,
        tag_weight: float = TAG_MATCH_WEIGHT,
        importance_weight: float = IMPORTANCE_WEIGHT,
        fact_confidence_weight: float = FACT_CONFIDENCE_WEIGHT,
        recency_decay: float = RECENCY_DECAY_SECONDS,
    ) -> None:
        self.semantic_weight = semantic_weight
        self.recency_weight = recency_weight
        self.tag_weight = tag_weight
        self.importance_weight = importance_weight
        self.fact_confidence_weight = fact_confidence_weight
        self.recency_decay = recency_decay

    def compute_recency_score(self, timestamp: float, now: float | None = None) -> float:
        """Compute recency score with exponential decay.

        Returns 1.0 for now, decaying toward 0.0 as age → recency_decay.
        ``now`` can be passed in when scoring a batch to avoid repeated clock
        reads and keep every item on the same time base.
        """
        age = (now if now is not None else time.time()) - timestamp
        if age <= 0:
            return 1.0
        # Exponential decay
        score = max(0.0, 1.0 - (age / self.recency_decay))
        return score

    def compute_tag_match_score(
        self, item_tags: list[str], query_tags: list[str]
    ) -> float:
        """Compute tag overlap score (Jaccard-like)."""
        if not item_tags or not query_tags:
            return 0.0
        item_set = {t.lower() for t in item_tags}
        query_set = {t.lower() for t in query_tags}
        intersection = item_set & query_set
        union = item_set | query_set
        return len(intersection) / len(union) if union else 0.0

    def rank(
        self,
        results: list[dict],
        query_tags: list[str] | None = None,
    ) -> list[dict]:
        """Rank retrieval results using the hybrid scoring function.

        Each result dict should have:
            - score: float (semantic similarity from vector search)
            - metadata.timestamp: float (unix timestamp)
            - metadata.tags: list[str] (optional)
        """
        now = time.time()
        # Build the query tag set once instead of once per result.
        query_tag_set = {t.lower() for t in query_tags} if query_tags else set()
        scored = []

        for item in results:
            semantic_score = item.get("score", 0.0) or 0.0

            metadata = item.get("metadata") or {}
            timestamp = metadata.get("timestamp")
            if timestamp is None:
                timestamp = now
            item_tags = metadata.get("tags") or []

            importance_score = item.get("importance", 0.5)
            confidence_score = item.get("confidence", metadata.get("confidence", 1.0))
            if confidence_score is None:
                confidence_score = 1.0
            recency_score = self.compute_recency_score(timestamp, now)

            if item_tags and query_tag_set:
                item_tag_set = {t.lower() for t in item_tags}
                union = item_tag_set | query_tag_set
                tag_score = len(item_tag_set & query_tag_set) / len(union) if union else 0.0
            else:
                tag_score = 0.0

            final_score = (
                self.semantic_weight * semantic_score
                + self.recency_weight * recency_score
                + self.tag_weight * tag_score
                + self.importance_weight * importance_score
                + self.fact_confidence_weight * float(confidence_score)
            )

            # Phase 3.5: Priority Boost for identity and preference facts
            fact_category = item.get("category") or metadata.get("category") or metadata.get("type")
            if fact_category in ("identity", "preference"):
                final_score += 1.5

            # Mutate a shallow copy; avoids re-reading dict keys during sort.
            scored_item = {
                **item,
                "semantic_score": semantic_score,
                "final_score": final_score,
                "_timestamp": timestamp,
            }
            scored.append(scored_item)

        # Sort by final score descending, then by timestamp descending (newer first) as tiebreaker
        # This ensures that when two memories have similar relevance scores,
        # the more recent one appears first — critical for conflict resolution.
        scored.sort(key=lambda x: (x["final_score"], x.get("_timestamp", 0)), reverse=True)

        logger.debug(
            "retrieval_ranked",
            total_items=len(scored),
            top_score=scored[0]["final_score"] if scored else 0,
        )

        return scored
