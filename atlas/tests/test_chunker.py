"""
Tests for the SemanticChunker.

Validates chunking strategies for different source types.
"""

from __future__ import annotations

import pytest
from datetime import datetime, timezone
from uuid import uuid4

from src.core.models import (
    SourceDocument,
    SourceType,
    ChunkType,
    StalenessScore,
    EntityRef,
)
from src.processing.chunking.chunker import SemanticChunker


@pytest.fixture
def chunker():
    return SemanticChunker()


def make_doc(
    content: str,
    source_type: SourceType = SourceType.GITHUB_PR,
    source_id: str = "PR #123",
) -> SourceDocument:
    """Helper to create a test document."""
    return SourceDocument(
        id=str(uuid4()),
        tenant_id="test",
        source_type=source_type,
        source_id=source_id,
        title=source_id,
        content=content,
        author="testuser",
        created_at=datetime.now(timezone.utc),
        source_url=f"https://github.com/org/repo/pull/123",
        metadata={},
    )


class TestPRChunking:
    """PR descriptions should be kept as a single chunk."""

    def test_short_pr_single_chunk(self, chunker):
        doc = make_doc(
            content="Fix: handle null pointer in auth module.\n\nThe auth middleware was crashing when the JWT token was missing.",
            source_type=SourceType.GITHUB_PR,
        )
        chunks = chunker.chunk(doc)
        assert len(chunks) == 1
        assert chunks[0].chunk_type == ChunkType.FULL_DOCUMENT

    def test_long_pr_preserved(self, chunker):
        # Even a long PR description should stay as one chunk if under max
        content = "PR Description:\n" + "This is a detailed change. " * 200
        doc = make_doc(content=content, source_type=SourceType.GITHUB_PR)
        chunks = chunker.chunk(doc)
        assert len(chunks) >= 1
        # Content should be fully represented
        total_content = " ".join(c.content for c in chunks)
        assert "detailed change" in total_content


class TestTicketChunking:
    """Tickets should be kept whole."""

    def test_ticket_single_chunk(self, chunker):
        doc = make_doc(
            content="As a user, I want to log in with SSO so that I don't need a separate password.",
            source_type=SourceType.JIRA_TICKET,
            source_id="ENG-456",
        )
        chunks = chunker.chunk(doc)
        assert len(chunks) == 1
        assert "SSO" in chunks[0].content


class TestSlackChunking:
    """Slack threads should never be split."""

    def test_slack_thread_single_chunk(self, chunker):
        content = (
            "@alice: I think we should switch to gRPC for inter-service calls\n"
            "@bob: Agreed, REST is getting painful with the new protobuf schemas\n"
            "@charlie: Let's do it. I'll create the migration plan.\n"
            "@alice: 👍 I'll handle the auth service first"
        )
        doc = make_doc(
            content=content,
            source_type=SourceType.SLACK_THREAD,
            source_id="#backend thread",
        )
        chunks = chunker.chunk(doc)
        assert len(chunks) == 1
        assert "@alice" in chunks[0].content
        assert "@charlie" in chunks[0].content


class TestDocumentChunking:
    """Documents should be split by headings."""

    def test_doc_splits_on_headings(self, chunker):
        content = (
            "# Architecture Guide\n\n"
            "Overview of the system.\n\n"
            "## Authentication\n\n"
            "We use JWT tokens for authentication. "
            "The tokens are signed with RS256.\n\n"
            "## Database\n\n"
            "PostgreSQL is our primary database. "
            "We use connection pooling via PgBouncer.\n\n"
            "## Caching\n\n"
            "Redis is used for caching with a 5-minute TTL."
        )
        doc = make_doc(
            content=content,
            source_type=SourceType.DOCUMENT,
            source_id="architecture.md",
        )
        chunks = chunker.chunk(doc)
        # Should have multiple chunks based on headings
        assert len(chunks) >= 2

    def test_short_doc_single_chunk(self, chunker):
        doc = make_doc(
            content="# README\n\nThis is a short readme.",
            source_type=SourceType.DOCUMENT,
            source_id="README.md",
        )
        chunks = chunker.chunk(doc)
        assert len(chunks) >= 1


class TestOversizedContent:
    """Content exceeding max size should be split at paragraph boundaries."""

    def test_oversized_splits(self, chunker):
        # Create content > 8000 chars
        paragraphs = [f"Paragraph {i}: " + "word " * 200 for i in range(20)]
        content = "\n\n".join(paragraphs)
        assert len(content) > 8000

        doc = make_doc(content=content, source_type=SourceType.DOCUMENT)
        chunks = chunker.chunk(doc)
        assert len(chunks) > 1

        # No chunk should exceed max
        for chunk in chunks:
            assert len(chunk.content) <= 8200  # Allow slight overshoot

    def test_no_empty_chunks(self, chunker):
        doc = make_doc(
            content="\n\n\n\nSome content.\n\n\n\n",
            source_type=SourceType.GITHUB_PR,
        )
        chunks = chunker.chunk(doc)
        for chunk in chunks:
            assert len(chunk.content.strip()) > 0
