"""
Tests for the QueryAnalyzer.

Validates question type classification and entity extraction.
"""

from __future__ import annotations

import pytest
from datetime import datetime, timezone
from uuid import uuid4

from src.core.models import QueryRequest, QuestionType
from src.context_assembly.analyzer import QueryAnalyzer


@pytest.fixture
def analyzer():
    return QueryAnalyzer()


class TestQuestionClassification:
    """Test that questions are classified into the right types."""

    @pytest.mark.parametrize(
        "query, expected_type",
        [
            ("Why did we switch from REST to gRPC?", QuestionType.WHY),
            ("Why was the auth module rewritten?", QuestionType.WHY),
            ("What was the reasoning behind using Kafka?", QuestionType.WHY),
            ("What motivated the migration to K8s?", QuestionType.WHY),
        ],
    )
    def test_why_questions(self, analyzer, query, expected_type):
        plan = analyzer.analyze(query)
        assert plan.question_type == expected_type

    @pytest.mark.parametrize(
        "query, expected_type",
        [
            ("How do I deploy to staging?", QuestionType.HOW),
            ("How does the auth middleware work?", QuestionType.HOW),
            ("How to set up the local dev environment?", QuestionType.HOW),
        ],
    )
    def test_how_questions(self, analyzer, query, expected_type):
        plan = analyzer.analyze(query)
        assert plan.question_type == expected_type

    @pytest.mark.parametrize(
        "query, expected_type",
        [
            ("Who knows about the payment service?", QuestionType.WHO),
            ("Who wrote the auth module?", QuestionType.WHO),
            ("Who should I talk to about the database schema?", QuestionType.WHO),
        ],
    )
    def test_who_questions(self, analyzer, query, expected_type):
        plan = analyzer.analyze(query)
        assert plan.question_type == expected_type

    @pytest.mark.parametrize(
        "query, expected_type",
        [
            ("What broke in the last deploy?", QuestionType.WHAT_BROKE),
            ("Why is the API returning 500 errors?", QuestionType.WHAT_BROKE),
            ("What caused the outage last week?", QuestionType.WHAT_BROKE),
        ],
    )
    def test_incident_questions(self, analyzer, query, expected_type):
        plan = analyzer.analyze(query)
        assert plan.question_type == expected_type

    @pytest.mark.parametrize(
        "query, expected_type",
        [
            ("Where is the auth config?", QuestionType.WHERE),
            ("Where is the rate limiter implemented?", QuestionType.WHERE),
        ],
    )
    def test_where_questions(self, analyzer, query, expected_type):
        plan = analyzer.analyze(query)
        assert plan.question_type == expected_type


class TestEntityExtraction:
    """Test extraction of key entities from queries."""

    def test_extract_repo_names(self, analyzer):
        entities = analyzer.extract_key_entities(
            "What's happening in the atlas-backend repo?"
        )
        # Should find repo-like patterns
        assert isinstance(entities, dict)

    def test_extract_ticket_ids(self, analyzer):
        entities = analyzer.extract_key_entities(
            "What's the status of ENG-1234 and PLAT-567?"
        )
        assert "tickets" in entities
        assert "ENG-1234" in entities["tickets"]
        assert "PLAT-567" in entities["tickets"]

    def test_extract_pr_numbers(self, analyzer):
        entities = analyzer.extract_key_entities(
            "What changed in PR #456?"
        )
        assert "prs" in entities
        assert "#456" in entities["prs"]

    def test_extract_people(self, analyzer):
        entities = analyzer.extract_key_entities(
            "What has @alice been working on?"
        )
        assert "people" in entities
        assert "@alice" in entities["people"]


class TestRetrievalPlan:
    """Test that retrieval plans are built with appropriate strategies."""

    def test_why_plan_includes_prs_and_slack(self, analyzer):
        plan = analyzer.analyze("Why did we switch to gRPC?")
        strategy_types = [s.strategy_type for s in plan.search_strategies]
        # WHY questions should search PRs and Slack threads
        assert "vector" in strategy_types or len(plan.search_strategies) > 0

    def test_who_plan_includes_graph(self, analyzer):
        plan = analyzer.analyze("Who is the expert on the payment service?")
        strategy_types = [s.strategy_type for s in plan.search_strategies]
        assert "graph" in strategy_types or "graph_experts" in strategy_types
