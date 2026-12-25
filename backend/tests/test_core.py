"""Tests for the core pipeline components."""

from __future__ import annotations

from kimiko.core.intent import IntentClassifier
from kimiko.core.ranking import RetrievalRanker
from kimiko.core.token_manager import TokenManager
from kimiko.models.schemas import Intent, Message, Role


class TestIntentClassifier:
    """Tests for the rule-based intent classifier."""

    def setup_method(self):
        self.classifier = IntentClassifier()

    def test_greeting_intent(self):
        result = self.classifier.classify("Hello there!")
        assert result.intent == Intent.GREETING

    def test_code_intent(self):
        result = self.classifier.classify("Write a Python function to sort a list")
        assert result.intent == Intent.CODE

    def test_question_intent(self):
        result = self.classifier.classify("What is machine learning?")
        assert result.intent == Intent.QUESTION

    def test_default_chat(self):
        result = self.classifier.classify("random gibberish xyz")
        assert result.intent == Intent.CHAT

    def test_confidence_range(self):
        result = self.classifier.classify("Explain recursion to me")
        assert 0.0 <= result.confidence <= 1.0


class TestTokenManager:
    """Tests for token budgeting and truncation."""

    def setup_method(self):
        self.tm = TokenManager()

    def test_count_tokens(self):
        text = "Hello world"
        tokens = self.tm.count_tokens(text)
        assert tokens > 0

    def test_truncate_messages_keeps_last(self):
        messages = [
            Message(role=Role.USER, content="first message " * 100),
            Message(role=Role.USER, content="second message " * 100),
            Message(role=Role.USER, content="last message"),
        ]
        truncated = self.tm.truncate_messages(messages, max_tokens=50)
        assert len(truncated) > 0
        assert truncated[-1].content == "last message"

    def test_get_budget_known_model(self):
        budget = self.tm.get_budget("qwen2.5")
        assert "system" in budget
        assert "history" in budget

    def test_get_budget_unknown_model(self):
        budget = self.tm.get_budget("unknown-model")
        assert "system" in budget  # Falls back to default

    def test_allocate_budget(self):
        budget = self.tm.allocate_budget("qwen2.5")
        assert "system" in budget
        assert "context_window" not in budget  # Window is popped

    def test_truncate_text(self):
        long_text = "x" * 10000
        truncated = self.tm.truncate_text(long_text, max_tokens=10)
        assert len(truncated) < len(long_text)

    def test_truncate_text_non_positive_budget(self):
        assert self.tm.truncate_text("hello world", max_tokens=0) == ""
        assert self.tm.truncate_text("hello world", max_tokens=-5) == ""

    def test_truncate_messages_accounts_for_images(self):
        messages = [
            Message(role=Role.USER, content="earlier", images=["img1"]),
            Message(role=Role.USER, content="latest", images=["img2"]),
        ]
        # Each image is IMAGE_TOKEN_ESTIMATE (1000), so two messages exceed 1500
        truncated = self.tm.truncate_messages(messages, max_tokens=1500)
        assert len(truncated) == 1
        assert truncated[0].content == "latest"

    def test_context_builder_enforces_retrieval_budget_across_facts_and_memories(self):
        from kimiko.core.context_builder import ContextBuilder
        from kimiko.models.schemas import RetrievalResult

        cb = ContextBuilder(self.tm)
        # llama3 has retrieval=1000; create facts & memories that exceed 1000 tokens combined
        results = [
            RetrievalResult(
                id=f"f{i}",
                text=f"User fact number {i} " + ("detail " * 40),
                score=0.9,
                source="fact_store",
            )
            for i in range(15)
        ] + [
            RetrievalResult(
                id=f"m{i}",
                text=f"Memory item number {i} " + ("detail " * 40),
                score=0.8,
                source="semantic",
            )
            for i in range(15)
        ]
        built = cb.build("hello", "llama3", retrieval_results=results)
        assert self.tm.count_tokens(built["prompt"]) <= 1200


class TestRetrievalRanker:
    """Tests for hybrid retrieval ranking."""

    def setup_method(self):
        self.ranker = RetrievalRanker()

    def test_rank_by_semantic_score(self):
        import time
        results = [
            {"text": "low score", "score": 0.3, "metadata": {"timestamp": time.time(), "tags": []}},
            {"text": "high score", "score": 0.9, "metadata": {"timestamp": time.time(), "tags": []}},
        ]
        ranked = self.ranker.rank(results)
        assert ranked[0]["text"] == "high score"

    def test_recency_decay(self):
        import time
        recent = time.time()
        old = time.time() - 30 * 24 * 3600  # 30 days ago

        assert self.ranker.compute_recency_score(recent) > self.ranker.compute_recency_score(old)

    def test_tag_matching(self):
        score = self.ranker.compute_tag_match_score(
            ["python", "ai"], ["python", "robotics"]
        )
        assert 0.0 < score < 1.0

    def test_empty_results(self):
        ranked = self.ranker.rank([])
        assert ranked == []
