"""
Tests for the EntityLinker.

Validates entity extraction and cross-reference detection.
"""

from __future__ import annotations

import pytest

from src.processing.entity_linking.linker import EntityLinker


@pytest.fixture
def linker():
    return EntityLinker(tenant_id="test")


class TestEntityExtraction:
    """Test regex-based entity extraction from text."""

    def test_extract_pr_references(self, linker):
        text = "This fixes the bug from PR #123 and is related to #456."
        entities = linker.extract_entities(text)
        pr_ids = [e.id for e in entities if e.type == "pr"]
        assert "#123" in pr_ids or "123" in pr_ids

    def test_extract_jira_tickets(self, linker):
        text = "Implements ENG-1234. Also related to PLAT-567 and DATA-89."
        entities = linker.extract_entities(text)
        ticket_ids = [e.id for e in entities if e.type == "ticket"]
        assert any("ENG-1234" in t for t in ticket_ids)
        assert any("PLAT-567" in t for t in ticket_ids)

    def test_extract_github_urls(self, linker):
        text = "See https://github.com/org/repo/pull/789 for context."
        entities = linker.extract_entities(text)
        assert len(entities) > 0

    def test_extract_slack_mentions(self, linker):
        text = "Asked <@U1234567> about this in <#C7654321|backend>."
        entities = linker.extract_entities(text)
        user_ids = [e.id for e in entities if e.type == "user"]
        channel_ids = [e.id for e in entities if e.type == "channel"]
        assert len(user_ids) > 0 or len(channel_ids) > 0

    def test_no_entities_in_plain_text(self, linker):
        text = "This is just a regular sentence with no references."
        entities = linker.extract_entities(text)
        # Should find few or no entities
        assert len(entities) <= 1  # might detect "concepts"

    def test_extract_multiple_entity_types(self, linker):
        text = (
            "PR #100 fixes ENG-200. Discussed in #backend with @alice. "
            "See https://github.com/org/repo/issues/300"
        )
        entities = linker.extract_entities(text)
        types = {e.type for e in entities}
        # Should find multiple types
        assert len(types) >= 2
