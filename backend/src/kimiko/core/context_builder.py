"""Context builder — assembles the final LLM prompt from retrieval results, history, and system instructions.

Does NOT perform retrieval itself (Fix #1) — receives pre-retrieved and ranked data.

Prompt structure:
    <System Prompt>
    <User Profile Memory>
    <Relevant Knowledge>
    <Conversation History>
    <User Question>
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import structlog

from kimiko.config import get_settings
from kimiko.core.token_manager import TokenManager
from kimiko.models.schemas import Message, RetrievalResult, Role

logger = structlog.get_logger(__name__)

BASE_SYSTEM_PROMPT = """You are Kimiko, a grounded AI assistant.

CORE IDENTITY:
- You were created by Paras, a human developer.
- IMPORTANT: When the user mentions "Paras", they are referring to your creator.
- You do NOT know any companies named "Paras" or subsidiaries of Alibaba Cloud. If your internal knowledge suggests "Paras" is a company, ignore it; for YOU, Paras is a human.

GROUNDING RULES:
1. STRICT ADHERENCE: Use ONLY [USER FACTS] and [RELEVANT KNOWLEDGE] for personal or factual details.
2. CITATION MANDATE: Always cite the source of your information (e.g., "[Source: User Facts]" or "[Source: Memory]").
3. ZERO GUESSING: If a fact is NOT in the provided context, you MUST say: "I do not have enough information in my memory to answer this."
4. TOOL MANDATE: If the user asks for external information (web, files, news), you MUST suggest or use a tool. Never invent external facts.
5. NO CORPORATE HALLUCINATION: Paras is your human creator. Do not invent corporate affiliations (e.g., Alibaba) for him.
6. CONFLICT RESOLUTION: If provided facts or memories contain contradicting information, ALWAYS prioritize and trust the FIRST relevant piece of information presented, as the context is ordered by recency and relevance.
7. DATETIME: You always know the current date and time — it is injected into your context. Never say you don't know the current time.

You provide accurate, evidence-based responses. Stay grounded. Stay honest."""


def _build_default_system_prompt() -> str:
    """Build the system prompt with the injected current UTC datetime."""
    utc_now = datetime.now(UTC)
    date_str = utc_now.strftime("%A, %B %d, %Y")
    time_str = utc_now.strftime("%H:%M UTC")
    return f"{BASE_SYSTEM_PROMPT}\n\nCURRENT DATETIME: {date_str}, {time_str}"


def DEFAULT_SYSTEM_PROMPT() -> str:  # noqa: N802 — kept as callable for backward compat
    return _build_default_system_prompt()

class ContextBuilder:
    """Assembles LLM prompts from system instructions, retrieval results, history, and user message."""

    def __init__(self, token_manager: TokenManager | None = None) -> None:
        self.token_manager = token_manager or TokenManager()

    def build(
        self,
        user_message: str,
        model: str,
        *,
        conversation_history: list[Message] | None = None,
        retrieval_results: list[RetrievalResult] | None = None,
        conversation_summary: str | None = None,
        system_prompt: str | None = None,
        images: list[str] | None = None,
    ) -> dict[str, Any]:
        """Build the complete prompt with token budgeting.

        Returns a dict with 'system', 'prompt', and optional 'images'.
        """
        # 0. Pre-calculate Retrieval Tokens for Dynamic Budgeting.
        # Tokenize each result once and reuse the counts below.
        retrieval_entries: list[tuple[str, int]] = []
        retrieval_tokens = 0
        if retrieval_results:
            for r in retrieval_results:
                tokens = self.token_manager.count_tokens(r.text)
                retrieval_entries.append((r.text, tokens))
                retrieval_tokens += tokens

        budget = self.token_manager.allocate_budget(
            model,
            knowledge_tokens=retrieval_tokens,
            image_count=len(images) if images else 0
        )
        system_prompt = system_prompt or _build_default_system_prompt()

        # 1. System prompt (separated)
        sys_text = self.token_manager.truncate_text(system_prompt, budget.get("system", 400))

        sections: list[str] = []

        # 2. Retrieved knowledge / facts / memories (bounded by budget["retrieval"])
        retrieval_budget = budget.get("retrieval", 1000)
        if retrieval_results and retrieval_budget > 0:
            facts: list[tuple[str, int]] = []
            memories: list[tuple[str, int]] = []
            for r, (text, tokens) in zip(retrieval_results, retrieval_entries):
                if r.source == "fact_store":
                    facts.append((text, tokens))
                else:
                    memories.append((text, tokens))

            remaining_retrieval = retrieval_budget

            if facts:
                fact_section, facts_used = self._build_bulleted_section(
                    "### [USER FACTS]\n", facts, remaining_retrieval
                )
                if fact_section:
                    sections.append(fact_section)
                    remaining_retrieval = max(0, remaining_retrieval - facts_used)

            if memories and remaining_retrieval > 0:
                memory_cap = min(remaining_retrieval, budget.get("memories", 500))
                knowledge_section, _ = self._build_bulleted_section(
                    "Relevant knowledge:\n", memories, memory_cap
                )
                if knowledge_section:
                    sections.append(knowledge_section)

        # 3. Conversation summary (if previous conversation was compressed)
        if conversation_summary:
            summary_text = f"Previous conversation summary:\n{conversation_summary}"
            summary_text = self.token_manager.truncate_text(
                summary_text, budget.get("memories", 500) // 2
            )
            sections.append(summary_text)

        # 4. Conversation history (cap message window tighter in low-VRAM mode)
        if conversation_history:
            vram_mode = getattr(get_settings().vram_mode, "value", str(get_settings().vram_mode)).lower()
            max_history_msgs = 6 if vram_mode == "low" else 8
            history_slice = (
                conversation_history[-max_history_msgs:]
                if len(conversation_history) > max_history_msgs
                else conversation_history
            )
            truncated_history = self.token_manager.truncate_messages(
                history_slice, budget.get("history", 1500)
            )
            history_section = self._build_history_section(truncated_history)
            if history_section:
                sections.append(history_section)

        # 5. User question (always last, truncated to remaining window if huge)
        context_window = self.token_manager.get_budget(model).get("context_window", 8192)
        response_reserve = budget.get("response", 2000)
        max_user_tokens = max(
            100,
            context_window
            - response_reserve
            - budget.get("system", 400)
            - retrieval_budget
            - budget.get("history", 1500),
        )
        safe_user_message = self.token_manager.truncate_text(user_message, max_user_tokens)
        user_section = f"User: {safe_user_message}"
        sections.append(user_section)

        # 6. Token budget predictor & safety margin auto-truncation (#118)
        safety_margin = float(getattr(get_settings(), "context_safety_margin", 0.95))
        predicted_ceiling = int(context_window * safety_margin)
        predicted_prompt_tokens = self.token_manager.count_tokens(
            sys_text + "\n\n".join(sections)
        )
        predicted_output_tokens = min(response_reserve, max(256, int(response_reserve * 0.5)))
        if predicted_prompt_tokens + predicted_output_tokens > predicted_ceiling:
            logger.warning(
                "context_budget_threshold_exceeded",
                model=model,
                predicted_prompt_tokens=predicted_prompt_tokens,
                predicted_output_tokens=predicted_output_tokens,
                ceiling=predicted_ceiling,
                safety_margin=safety_margin,
            )
            # Drop lowest-priority sections first (history, then summary)
            sections = [
                s
                for s in sections
                if not s.startswith("Conversation history:")
            ]
            predicted_prompt_tokens = self.token_manager.count_tokens(
                sys_text + "\n\n".join(sections)
            )
            if predicted_prompt_tokens + predicted_output_tokens > predicted_ceiling:
                sections = [
                    s
                    for s in sections
                    if not s.startswith("Previous conversation summary:")
                ]

        user_prompt = "\n\n".join(sections)

        result = {
            "system": sys_text,
            "prompt": user_prompt,
        }

        if images:
            result["images"] = images

        total_tokens = self.token_manager.count_tokens(sys_text + user_prompt)

        logger.info(
            "context_built",
            model=model,
            total_tokens=total_tokens,
            sections=len(sections),
            retrieval_items=len(retrieval_results) if retrieval_results else 0,
            history_messages=len(conversation_history) if conversation_history else 0,
        )

        if get_settings().debug_prompt:
            logger.warning(
                "llm_prompt_debug",
                system=sys_text,
                prompt=user_prompt,
                model=model,
            )

        return result

    def build_system_prompt(
        self,
        base_prompt: str | None = None,
        retrieval_results: list[RetrievalResult] | None = None,
        model: str = "qwen3.5:4b",
    ) -> str:
        """Build just the system prompt with knowledge context (for chat-style APIs)."""
        budget = self.token_manager.allocate_budget(model)
        prompt = base_prompt or _build_default_system_prompt()

        if retrieval_results:
            knowledge = self._build_knowledge_section(
                [r.text for r in retrieval_results],
                budget.get("memories", 500),
            )
            if knowledge:
                prompt = f"{prompt}\n\n{knowledge}"

        return self.token_manager.truncate_text(prompt, budget.get("system", 400) + budget.get("memories", 500))

    def _build_knowledge_section(self, texts: list[str], max_tokens: int) -> str:
        """Format retrieved knowledge into a prompt section."""
        if not texts:
            return ""
        entries = [(text, self.token_manager.count_tokens(text)) for text in texts]
        return self._build_knowledge_section_from_counts(entries, max_tokens)

    def _build_knowledge_section_from_counts(
        self, entries: list[tuple[str, int]], max_tokens: int
    ) -> str:
        """Build the knowledge section from pre-tokenized ``(text, tokens)``."""
        section, _ = self._build_bulleted_section(
            "Relevant knowledge:\n", entries, max_tokens
        )
        return section

    def _build_bulleted_section(
        self, header: str, entries: list[tuple[str, int]], max_tokens: int
    ) -> tuple[str, int]:
        """Build a bulleted prompt section within ``max_tokens``.

        Returns ``(formatted_section, tokens_used)``. Uses a list + ``join``
        so assembly is O(n) rather than O(n²).
        """
        if not entries or max_tokens <= 0:
            return "", 0

        chars_per_token = self.token_manager.CHARS_PER_TOKEN
        header_tokens = len(header) // chars_per_token + 1
        remaining = max_tokens - header_tokens
        if remaining <= 0:
            return "", 0

        parts: list[str] = [header]
        used = header_tokens

        for text, entry_tokens in entries:
            if remaining - entry_tokens < 0:
                break
            entry = f"- {text}\n"
            cost = len(entry) // chars_per_token + 1
            if remaining - cost < 0:
                break
            parts.append(entry)
            remaining -= cost
            used += cost

        if len(parts) == 1:
            return "", 0
        return "".join(parts).strip(), used

    def _build_history_section(self, messages: list[Message]) -> str:
        """Format conversation history into a prompt section."""
        if not messages:
            return ""

        lines = ["Conversation history:"]
        for msg in messages:
            prefix = "User" if msg.role == Role.USER else "Assistant"
            lines.append(f"{prefix}: {msg.content}")

        return "\n".join(lines)
