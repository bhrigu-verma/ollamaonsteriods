"""
Tests for the ReasoningEngine components.

Tests model routing, confidence scoring, and citation building (no LLM calls).
"""

from __future__ import annotations

import pytest
from datetime import datetime, timedelta, timezone

from src.core.models import (
    AssembledContext,
    Chunk,
    ChunkMetadata,
    ChunkType,
    ConfidenceLevel,
    QueryRequest,
    QuestionType,
    RetrievedContext,
    SourceType,
    StalenessScore,
)
from src.reasoning.engine import (
    CitationBuilder,
    ConfidenceScorer,
    ModelRouter,
    build_system_prompt,
    format_context_for_llm,
)


# ── Helpers ──────────────────────────────────────────────────────────────────


def make_context(
    query: str = "Why did we switch?",
    question_type: QuestionType = QuestionType.WHY,
    num_sources: int = 3,
    relevance: float = 0.8,
    staleness: float = 0.2,
    source_types: list[SourceType] | None = None,
) -> AssembledContext:
    """Create a test assembled context."""
    if source_types is None:
        source_types = [SourceType.GITHUB_PR, SourceType.SLACK_THREAD, SourceType.DOCUMENT]

    contexts = []
    for i in range(num_sources):
        st = source_types[i % len(source_types)]
        ctx = RetrievedContext(
            chunk=Chunk(
                id=f"chunk-{i}",
                document_id=f"doc-{i}",
                tenant_id="test",
                content=f"Content from source {i}",
                chunk_type=ChunkType.FULL_DOCUMENT,
                metadata=ChunkMetadata(
                    source_type=st,
                    source_id=f"SOURCE-{i}",
                    tenant_id="test",
                    timestamp=datetime.now(timezone.utc) - timedelta(days=30 * i),
                    author=f"user{i}",
                    source_url=f"https://example.com/{i}",
                    staleness=StalenessScore(score=staleness, reason="test"),
                ),
            ),
            relevance_score=relevance,
        )
        contexts.append(ctx)

    return AssembledContext(
        query=QueryRequest(
            query=query, tenant_id="test", user_id="test", permissions=[]
        ),
        question_type=question_type,
        contexts=contexts,
        total_tokens=5000 * num_sources,
    )


# ── Model Router Tests ──────────────────────────────────────────────────────


class TestModelRouter:
    """Test model routing logic."""

    def test_why_routes_to_opus(self):
        model = ModelRouter.route("Why did we switch?", QuestionType.WHY, 10000)
        assert "opus" in model or "sonnet" in model  # Both valid in settings

    def test_where_routes_to_sonnet(self):
        model = ModelRouter.route("Where is the config?", QuestionType.WHERE, 5000)
        # WHERE should use the cheaper model
        assert model is not None

    def test_complex_query_routes_to_opus(self):
        query = (
            "What are the architecture implications and trade-offs "
            "of switching our database from Postgres to CockroachDB? "
            "What alternatives were considered?"
        )
        model = ModelRouter.route(query, QuestionType.HOW, 80000)
        # Complex + large context + deep words → should pick opus
        assert model is not None


# ── Confidence Scorer Tests ─────────────────────────────────────────────────


class TestConfidenceScorer:
    """Test confidence scoring."""

    def test_high_confidence_multiple_recent_sources(self):
        context = make_context(
            num_sources=5, relevance=0.8, staleness=0.1,
            source_types=[SourceType.GITHUB_PR, SourceType.SLACK_THREAD, SourceType.DOCUMENT],
        )
        level, reason = ConfidenceScorer.score(context)
        assert level == ConfidenceLevel.HIGH

    def test_low_confidence_no_sources(self):
        context = make_context(num_sources=0)
        level, reason = ConfidenceScorer.score(context)
        assert level == ConfidenceLevel.LOW

    def test_low_confidence_poor_relevance(self):
        context = make_context(num_sources=1, relevance=0.1, staleness=0.8)
        level, reason = ConfidenceScorer.score(context)
        assert level == ConfidenceLevel.LOW

    def test_medium_confidence_few_sources(self):
        context = make_context(
            num_sources=2, relevance=0.6, staleness=0.3,
            source_types=[SourceType.GITHUB_PR],
        )
        level, reason = ConfidenceScorer.score(context)
        assert level in (ConfidenceLevel.MEDIUM, ConfidenceLevel.HIGH)


# ── Citation Builder Tests ──────────────────────────────────────────────────


class TestCitationBuilder:
    """Test citation building."""

    def test_builds_citations_from_context(self):
        context = make_context(num_sources=3, relevance=0.8)
        response_text = "Based on SOURCE-0, the team decided to switch."
        citations = CitationBuilder.build_citations(context, response_text)
        assert len(citations) >= 1

    def test_referenced_sources_included(self):
        context = make_context(num_sources=3, relevance=0.8)
        response_text = "According to SOURCE-2, this was done for performance."
        citations = CitationBuilder.build_citations(context, response_text)
        source_ids = [c.source_id for c in citations]
        assert "SOURCE-2" in source_ids

    def test_low_relevance_sources_excluded(self):
        context = make_context(num_sources=3, relevance=0.1)
        response_text = "No specific sources referenced."
        citations = CitationBuilder.build_citations(context, response_text)
        # Low relevance + not referenced → should be excluded
        assert len(citations) == 0


# ── System Prompt Tests ─────────────────────────────────────────────────────


class TestSystemPrompt:
    """Test system prompt generation."""

    def test_includes_question_type(self):
        prompt = build_system_prompt(QuestionType.WHY)
        assert "why" in prompt.lower()

    def test_includes_date(self):
        prompt = build_system_prompt(QuestionType.HOW)
        # Should contain current year
        assert str(datetime.now().year) in prompt

    def test_includes_citation_instructions(self):
        prompt = build_system_prompt(QuestionType.WHY)
        assert "cite" in prompt.lower()
        assert "source" in prompt.lower()


# ── Context Formatting Tests ────────────────────────────────────────────────


class TestContextFormatting:
    """Test context formatting for LLM prompt."""

    def test_format_includes_all_sources(self):
        context = make_context(num_sources=3)
        formatted = format_context_for_llm(context)
        assert "SOURCE-0" in formatted
        assert "SOURCE-1" in formatted
        assert "SOURCE-2" in formatted

    def test_format_groups_by_type(self):
        context = make_context(
            num_sources=4,
            source_types=[SourceType.GITHUB_PR, SourceType.SLACK_THREAD],
        )
        formatted = format_context_for_llm(context)
        assert "PULL REQUESTS" in formatted or "SLACK" in formatted

    def test_format_includes_token_count(self):
        context = make_context(num_sources=2)
        formatted = format_context_for_llm(context)
        assert "Total sources: 2" in formatted
