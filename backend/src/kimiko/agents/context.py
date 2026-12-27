"""Context management & shared blackboard for single agents and agent swarms.

Provides:
  - Token-budgeted compaction of LangChain message histories (never drops the
    most recent turns or the active goal, and summarizes older evicted turns).
  - Bounded observation truncation so one verbose tool output cannot exhaust
    an agent's context window or pollute sibling agents.
  - ``SharedContext`` blackboard keyed by ``task_id`` so dependent workers
    receive only compact, explicit summaries of their direct prerequisites.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from kimiko.core.token_manager import TokenManager


def _message_text(message: BaseMessage) -> str:
    content = message.content
    if isinstance(content, str):
        return content
    return str(content)


class AgentContextManager:
    """Manages isolated per-agent working context within strict token budgets."""

    def __init__(
        self,
        token_manager: TokenManager | None = None,
        *,
        max_history_tokens: int = 2400,
        max_observation_tokens: int = 800,
        min_recent_messages: int = 4,
    ) -> None:
        self.token_manager = token_manager or TokenManager()
        self.max_history_tokens = max(256, max_history_tokens)
        self.max_observation_tokens = max(128, max_observation_tokens)
        self.min_recent_messages = max(1, min_recent_messages)

    def truncate_observation(self, text: str, max_tokens: int | None = None) -> str:
        """Clamp a tool observation to ``max_tokens`` preserving head & tail cues."""
        limit = max_tokens if max_tokens is not None else self.max_observation_tokens
        if not text:
            return ""
        count = self.token_manager.count_tokens(text)
        if count <= limit:
            return text
        char_budget = max(160, limit * self.token_manager.CHARS_PER_TOKEN)
        head_len = int(char_budget * 0.7)
        tail_len = max(40, char_budget - head_len)
        omitted = max(0, len(text) - head_len - tail_len)
        return (
            f"{text[:head_len]}\n"
            f"... [{omitted} chars truncated for context budget] ...\n"
            f"{text[-tail_len:]}"
        )

    def compact_messages(
        self,
        messages: list[BaseMessage],
        *,
        max_tokens: int | None = None,
    ) -> list[BaseMessage]:
        """Compact ``messages`` to fit inside ``max_tokens``.

        Keeps the newest messages verbatim and folds evicted older turns into a
        single compact ``HumanMessage`` summary at the front.
        """
        if not messages:
            return []

        budget = max_tokens if max_tokens is not None else self.max_history_tokens
        counts = [self.token_manager.count_tokens(_message_text(m)) for m in messages]
        if sum(counts) <= budget:
            return list(messages)

        kept: list[BaseMessage] = []
        used = 0
        split_idx = len(messages)

        for idx in range(len(messages) - 1, -1, -1):
            cost = counts[idx]
            if kept and len(kept) >= self.min_recent_messages and used + cost > budget:
                break
            kept.append(messages[idx])
            used += cost
            split_idx = idx
            if len(kept) >= self.min_recent_messages and used >= budget:
                break

        kept.reverse()
        evicted = messages[:split_idx]
        if not evicted:
            return kept

        summary_budget = max(128, min(budget // 3, 600))
        summary_lines: list[str] = ["[Earlier Context Summary]:"]
        for msg in evicted[-12:]:
            role = "Assistant" if isinstance(msg, AIMessage) else "User"
            snippet = _message_text(msg).replace("\n", " ").strip()[:180]
            if snippet:
                summary_lines.append(f"- {role}: {snippet}")

        summary_text = self.token_manager.truncate_text(
            "\n".join(summary_lines), summary_budget
        )
        return [HumanMessage(content=summary_text), *kept]

    def format_prompt_history(
        self,
        messages: list[BaseMessage],
        *,
        max_tokens: int | None = None,
    ) -> str:
        """Compact ``messages`` and render them as a prompt transcript."""
        compacted = self.compact_messages(messages, max_tokens=max_tokens)
        lines: list[str] = []
        for msg in compacted:
            role = "Assistant" if isinstance(msg, AIMessage) else "User"
            lines.append(f"{role}: {_message_text(msg)}")
        return "\n".join(lines) + ("\n" if lines else "")


@dataclass
class ContextArtifact:
    """Compact structured result published by a subtask onto ``SharedContext``."""

    task_id: str
    role: str
    title: str
    summary: str
    status: str = "completed"
    metadata: dict[str, Any] = field(default_factory=dict)


class SharedContext:
    """Thread-safe blackboard isolating inter-agent handoffs to compact artifacts."""

    def __init__(
        self,
        context_manager: AgentContextManager | None = None,
        *,
        max_artifact_tokens: int = 500,
    ) -> None:
        self._cm = context_manager or AgentContextManager()
        self._max_artifact_tokens = max(100, max_artifact_tokens)
        self._artifacts: dict[str, ContextArtifact] = {}
        self._lock = threading.Lock()

    def publish(
        self,
        task_id: str,
        role: str,
        title: str,
        summary: str,
        *,
        status: str = "completed",
        metadata: dict[str, Any] | None = None,
    ) -> ContextArtifact:
        """Publish a token-bounded artifact summary for downstream dependents."""
        compact_summary = self._cm.truncate_observation(
            summary.strip(), max_tokens=self._max_artifact_tokens
        )
        artifact = ContextArtifact(
            task_id=task_id,
            role=role,
            title=title,
            summary=compact_summary,
            status=status,
            metadata=dict(metadata or {}),
        )
        with self._lock:
            self._artifacts[task_id] = artifact
        return artifact

    def get(self, task_id: str) -> ContextArtifact | None:
        with self._lock:
            return self._artifacts.get(task_id)

    def all_artifacts(self) -> list[ContextArtifact]:
        with self._lock:
            return list(self._artifacts.values())

    def build_dependency_context(
        self,
        depends_on: list[str],
        *,
        max_tokens: int = 1200,
    ) -> str:
        """Render ONLY the direct prerequisite artifacts for a worker agent."""
        if not depends_on:
            return ""
        with self._lock:
            items = [self._artifacts[tid] for tid in depends_on if tid in self._artifacts]
        if not items:
            return ""

        blocks = [
            f"[{art.task_id} · {art.role} · {art.status}] {art.title}\n{art.summary}"
            for art in items
        ]
        rendered = "Prerequisite Findings:\n\n" + "\n\n".join(blocks)
        return self._cm.token_manager.truncate_text(rendered, max_tokens)
