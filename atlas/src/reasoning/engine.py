"""
Reasoning Engine — LLM integration with streaming, routing, citations.

Uses Claude (Opus for complex, Sonnet for simple) with:
  - Query complexity routing to control costs
  - Streaming responses (non-negotiable for production)
  - Source citation extraction
  - Confidence scoring
  - Temporal awareness in system prompt
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any, AsyncIterator

import anthropic

from src.core.config import get_settings
from src.core.exceptions import LLMError, LLMRateLimitError
from src.core.logging import get_logger
from src.core.models import (
    AssembledContext,
    ConfidenceLevel,
    QueryResponse,
    QuestionType,
    RetrievedContext,
    SourceCitation,
    SourceType,
)
from src.processing.temporal.tagger import TemporalTagger

logger = get_logger(__name__)


# ── System Prompt ────────────────────────────────────────────────────────────

SYSTEM_PROMPT_TEMPLATE = """You are Atlas, an internal engineering assistant for {company_name}.
You have access to the company's entire engineering history: pull requests,
tickets, Slack discussions, architecture documentation, and incident reports.

When answering:
1. ALWAYS cite your sources using their IDs (PR numbers, ticket IDs, doc names, Slack thread dates).
   Format citations as [Source: PR #1234] or [Source: ENG-402] or [Source: #architecture thread, March 4 2022].
2. Flag if information might be outdated and explain why.
3. If you're uncertain, say so and explain what you'd need to be certain.
4. For "why" questions, trace the decision chain — what problem was being solved,
   who decided, and what alternatives were considered.
5. If multiple conflicting decisions exist, surface ALL of them with timestamps.
6. Prefer recent information over old information unless the old information
   represents a fundamental architectural decision that hasn't changed.

The current date is {current_date}. Information older than 18 months should be
treated as potentially outdated unless confirmed by recent activity.

You are answering a "{question_type}" question. Tailor your response accordingly:
- "why" → Focus on the decision chain, reasoning, and context
- "how" → Focus on implementation details, examples, and step-by-step guidance
- "who" → Focus on people, their expertise, and who to contact
- "what_broke" → Focus on the timeline, root cause, and resolution
- "where" → Focus on file paths, repositories, and code locations

Be concise but thorough. Engineers value precision over verbosity."""


def build_system_prompt(question_type: QuestionType) -> str:
    """Build the system prompt with current context."""
    settings = get_settings()
    return SYSTEM_PROMPT_TEMPLATE.format(
        company_name=settings.company_name,
        current_date=datetime.now(timezone.utc).strftime("%B %d, %Y"),
        question_type=question_type.value,
    )


# ── Context Formatting ──────────────────────────────────────────────────────


def format_context_for_llm(context: AssembledContext) -> str:
    """
    Format the assembled context into a string for the LLM prompt.

    Includes temporal annotations so the LLM knows what's fresh vs stale.
    """
    tagger = TemporalTagger(context.query.tenant_id)
    sections: list[str] = []

    sections.append("=" * 60)
    sections.append("CONTEXT FROM YOUR ENGINEERING KNOWLEDGE BASE")
    sections.append("=" * 60)

    # Group by source type for readability
    by_type: dict[str, list[RetrievedContext]] = {}
    for ctx in context.contexts:
        type_key = ctx.chunk.metadata.source_type.value
        by_type.setdefault(type_key, []).append(ctx)

    type_labels = {
        "github_pr": "📋 PULL REQUESTS",
        "github_issue": "🐛 ISSUES",
        "github_commit": "📝 COMMITS",
        "jira_ticket": "🎫 TICKETS",
        "jira_epic": "🎯 EPICS",
        "slack_thread": "💬 SLACK THREADS",
        "slack_message": "💬 SLACK MESSAGES",
        "document": "📄 DOCUMENTATION",
        "confluence_page": "📄 CONFLUENCE PAGES",
    }

    for source_type, ctxs in by_type.items():
        label = type_labels.get(source_type, f"📌 {source_type.upper()}")
        sections.append(f"\n{'─' * 40}")
        sections.append(f"{label}")
        sections.append(f"{'─' * 40}")

        for ctx in ctxs:
            meta = ctx.chunk.metadata
            temporal_note = tagger.get_temporal_context(ctx.chunk)

            sections.append(f"\n▸ [{meta.source_id}] {temporal_note}")
            if meta.source_url:
                sections.append(f"  URL: {meta.source_url}")
            if meta.author:
                sections.append(f"  Author: {meta.author}")
            sections.append(f"  Relevance: {ctx.relevance_score:.2f}")
            sections.append("")

            content = ctx.expanded_content or ctx.chunk.content
            sections.append(content)
            sections.append("")

    sections.append("=" * 60)
    sections.append(f"Total sources: {len(context.contexts)}")
    sections.append(f"Token budget used: ~{context.total_tokens:,}")
    sections.append("=" * 60)

    return "\n".join(sections)


# ── Query Complexity Router ─────────────────────────────────────────────────


class ModelRouter:
    """Routes queries to Opus (complex) or Sonnet (simple) to control costs."""

    @staticmethod
    def route(query: str, question_type: QuestionType, context_size: int) -> str:
        """
        Decide which model to use.

        Opus for: complex architectural questions, multi-step reasoning, debugging
        Sonnet for: factual lookups, code location, simple who/where questions
        """
        settings = get_settings()

        # Always Opus for these
        if question_type in (QuestionType.WHY, QuestionType.COMPARE):
            return settings.claude_opus_model

        # Always Sonnet for these
        if question_type in (QuestionType.WHERE, QuestionType.STATUS):
            return settings.claude_sonnet_model

        # Complexity heuristics
        complexity_score = 0

        # Long queries tend to be more complex
        if len(query.split()) > 20:
            complexity_score += 1

        # Large context = needs more reasoning
        if context_size > 50000:
            complexity_score += 1

        # Multiple question marks = multi-part question
        if query.count("?") > 1:
            complexity_score += 1

        # Words indicating deep reasoning
        deep_words = [
            "architecture", "design", "trade-off", "tradeoff", "compare",
            "implications", "consequences", "alternative", "strategy",
            "why not", "what if", "should we",
        ]
        if any(word in query.lower() for word in deep_words):
            complexity_score += 2

        if complexity_score >= 2:
            return settings.claude_opus_model
        return settings.claude_sonnet_model


# ── Confidence Scorer ────────────────────────────────────────────────────────


class ConfidenceScorer:
    """Scores confidence in the answer quality based on context signals."""

    @staticmethod
    def score(context: AssembledContext) -> tuple[ConfidenceLevel, str]:
        """
        Score confidence based on:
          - Number of corroborating sources
          - Recency of sources
          - Staleness scores
          - Retrieval relevance scores
        """
        if not context.contexts:
            return ConfidenceLevel.LOW, "No relevant sources found"

        scores = [c.relevance_score for c in context.contexts]
        avg_relevance = sum(scores) / len(scores) if scores else 0
        max_relevance = max(scores) if scores else 0

        staleness_scores = [
            c.chunk.metadata.staleness.score for c in context.contexts
        ]
        avg_staleness = sum(staleness_scores) / len(staleness_scores) if staleness_scores else 0

        num_sources = len(context.contexts)
        source_types = {c.chunk.metadata.source_type for c in context.contexts}

        # HIGH: multiple corroborating recent sources from different types
        if (
            num_sources >= 3
            and len(source_types) >= 2
            and avg_relevance > 0.6
            and avg_staleness < 0.4
        ):
            return ConfidenceLevel.HIGH, (
                f"{num_sources} corroborating sources from {len(source_types)} "
                f"different source types, mostly recent"
            )

        # MEDIUM: some sources but with caveats
        if num_sources >= 1 and max_relevance > 0.4:
            reasons = []
            if num_sources < 3:
                reasons.append(f"only {num_sources} source(s) found")
            if avg_staleness > 0.5:
                reasons.append("some sources may be outdated")
            if len(source_types) < 2:
                reasons.append("sources from a single type only")
            return ConfidenceLevel.MEDIUM, "; ".join(reasons) if reasons else "moderate evidence"

        # LOW: poor sources
        return ConfidenceLevel.LOW, (
            f"Low relevance scores (max: {max_relevance:.2f}) "
            f"or high staleness (avg: {avg_staleness:.2f})"
        )


# ── Citation Extractor ───────────────────────────────────────────────────────


class CitationBuilder:
    """Extracts and builds source citations from context and LLM response."""

    @staticmethod
    def build_citations(
        context: AssembledContext, response_text: str
    ) -> list[SourceCitation]:
        """
        Build citations from the assembled context.
        Also checks which sources were actually referenced in the response.
        """
        citations: list[SourceCitation] = []
        seen: set[str] = set()

        for ctx in context.contexts:
            meta = ctx.chunk.metadata
            source_id = meta.source_id

            if source_id in seen:
                continue
            seen.add(source_id)

            # Check if this source was mentioned in the response
            is_referenced = (
                source_id in response_text
                or meta.source_url in response_text
            )

            # Include top sources and any that were referenced
            if ctx.relevance_score > 0.4 or is_referenced:
                citations.append(
                    SourceCitation(
                        source_type=meta.source_type,
                        source_id=source_id,
                        source_url=meta.source_url,
                        title=source_id,  # TODO: load actual title
                        author=meta.author,
                        date=meta.timestamp,
                        relevance=f"Relevance: {ctx.relevance_score:.2f}",
                        is_potentially_outdated=meta.staleness.score > 0.7,
                        staleness_reason=meta.staleness.reason,
                    )
                )

        return citations


# ── Main Reasoning Engine ────────────────────────────────────────────────────


class ReasoningEngine:
    """
    The main reasoning engine. Takes assembled context, calls Claude,
    streams the response, and builds citations + confidence scores.
    """

    def __init__(self):
        settings = get_settings()
        self.client = anthropic.AsyncAnthropic(
            api_key=settings.anthropic_api_key.get_secret_value()
        )
        self.router = ModelRouter()
        self.scorer = ConfidenceScorer()
        self.citation_builder = CitationBuilder()
        self.max_tokens = settings.claude_max_tokens
        self.temperature = settings.claude_temperature

    async def answer(self, context: AssembledContext) -> QueryResponse:
        """
        Generate a complete answer (non-streaming).

        For most use cases, prefer answer_stream() instead.
        """
        start_time = time.time()

        model = self.router.route(
            context.query.query,
            context.question_type,
            context.total_tokens,
        )

        system_prompt = build_system_prompt(context.question_type)
        context_text = format_context_for_llm(context)
        user_message = f"{context_text}\n\n---\n\nQuestion: {context.query.query}"

        try:
            response = await self.client.messages.create(
                model=model,
                max_tokens=self.max_tokens,
                temperature=self.temperature,
                system=system_prompt,
                messages=[{"role": "user", "content": user_message}],
            )
        except anthropic.RateLimitError as e:
            raise LLMRateLimitError(model=model) from e
        except anthropic.APIError as e:
            raise LLMError(str(e), model=model) from e

        answer_text = response.content[0].text
        latency_ms = (time.time() - start_time) * 1000

        # Score confidence
        confidence, confidence_reason = self.scorer.score(context)

        # Build citations
        citations = self.citation_builder.build_citations(context, answer_text)

        tokens_used = (
            (response.usage.input_tokens or 0) + (response.usage.output_tokens or 0)
        )

        return QueryResponse(
            answer=answer_text,
            confidence=confidence,
            confidence_reason=confidence_reason,
            citations=citations,
            model_used=model,
            tokens_used=tokens_used,
            latency_ms=latency_ms,
        )

    async def answer_stream(
        self, context: AssembledContext
    ) -> AsyncIterator[str | QueryResponse]:
        """
        Generate a streaming answer. Yields text chunks as they arrive.

        The final yield is a complete QueryResponse with citations and confidence.
        """
        start_time = time.time()

        model = self.router.route(
            context.query.query,
            context.question_type,
            context.total_tokens,
        )

        system_prompt = build_system_prompt(context.question_type)
        context_text = format_context_for_llm(context)
        user_message = f"{context_text}\n\n---\n\nQuestion: {context.query.query}"

        full_response = ""
        total_tokens = 0

        try:
            async with self.client.messages.stream(
                model=model,
                max_tokens=self.max_tokens,
                temperature=self.temperature,
                system=system_prompt,
                messages=[{"role": "user", "content": user_message}],
            ) as stream:
                async for text in stream.text_stream:
                    full_response += text
                    yield text

                # Get final message for token counts
                final_message = await stream.get_final_message()
                total_tokens = (
                    (final_message.usage.input_tokens or 0)
                    + (final_message.usage.output_tokens or 0)
                )

        except anthropic.RateLimitError as e:
            raise LLMRateLimitError(model=model) from e
        except anthropic.APIError as e:
            raise LLMError(str(e), model=model) from e

        latency_ms = (time.time() - start_time) * 1000

        # Build the final response
        confidence, confidence_reason = self.scorer.score(context)
        citations = self.citation_builder.build_citations(context, full_response)

        yield QueryResponse(
            answer=full_response,
            confidence=confidence,
            confidence_reason=confidence_reason,
            citations=citations,
            model_used=model,
            tokens_used=total_tokens,
            latency_ms=latency_ms,
        )
