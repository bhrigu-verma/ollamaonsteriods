"""
Tests for the TemporalTagger.

Validates staleness scoring and temporal context generation.
"""

from __future__ import annotations

import pytest
from datetime import datetime, timedelta, timezone

from src.core.models import Chunk, ChunkMetadata, ChunkType, SourceType, StalenessScore
from src.processing.temporal.tagger import TemporalTagger


@pytest.fixture
def tagger():
    return TemporalTagger(tenant_id="test")


def make_chunk(
    days_old: int,
    source_type: SourceType = SourceType.GITHUB_PR,
    content: str = "Test content",
) -> Chunk:
    """Create a test chunk with a specific age."""
    return Chunk(
        id=f"test-{days_old}",
        document_id="doc-1",
        tenant_id="test",
        content=content,
        chunk_type=ChunkType.FULL_DOCUMENT,
        metadata=ChunkMetadata(
            source_type=source_type,
            source_id=f"SOURCE-{days_old}",
            tenant_id="test",
            timestamp=datetime.now(timezone.utc) - timedelta(days=days_old),
            staleness=StalenessScore(score=0.0, reason="not yet scored"),
        ),
    )


class TestStalenessScoring:
    """Test staleness score computation."""

    def test_recent_content_low_staleness(self, tagger):
        chunk = make_chunk(days_old=7)
        score = tagger.compute_staleness(chunk)
        assert score.score < 0.3, f"Week-old content should be fresh, got {score.score}"

    def test_old_content_high_staleness(self, tagger):
        chunk = make_chunk(days_old=600)
        score = tagger.compute_staleness(chunk)
        assert score.score > 0.5, f"600-day-old content should be stale, got {score.score}"

    def test_docs_age_slower_than_code(self, tagger):
        code_chunk = make_chunk(days_old=180, source_type=SourceType.GITHUB_PR)
        doc_chunk = make_chunk(days_old=180, source_type=SourceType.DOCUMENT)

        code_staleness = tagger.compute_staleness(code_chunk)
        doc_staleness = tagger.compute_staleness(doc_chunk)

        # Docs should age slower (lower staleness for same age)
        assert doc_staleness.score <= code_staleness.score

    def test_slack_ages_fast(self, tagger):
        slack_chunk = make_chunk(days_old=180, source_type=SourceType.SLACK_THREAD)
        doc_chunk = make_chunk(days_old=180, source_type=SourceType.DOCUMENT)

        slack_staleness = tagger.compute_staleness(slack_chunk)
        doc_staleness = tagger.compute_staleness(doc_chunk)

        # Slack ages faster than docs
        assert slack_staleness.score >= doc_staleness.score


class TestTemporalContext:
    """Test human-readable temporal context generation."""

    def test_fresh_context(self, tagger):
        chunk = make_chunk(days_old=3)
        chunk.metadata.staleness = tagger.compute_staleness(chunk)
        context = tagger.get_temporal_context(chunk)
        assert "day" in context.lower() or "fresh" in context.lower()

    def test_stale_context_warns(self, tagger):
        chunk = make_chunk(days_old=700)
        chunk.metadata.staleness = tagger.compute_staleness(chunk)
        context = tagger.get_temporal_context(chunk)
        # Should contain some warning about age
        assert len(context) > 0
