"""
Query Analyzer — Classifies questions and decomposes complex queries.

Understanding what KIND of question is being asked determines
which retrieval strategies to use:
  - "why" → need decisions + history (PRs, tickets, Slack threads)
  - "how" → need code + docs + examples
  - "who" → graph traversal (expertise)
  - "what broke" → incidents + postmortems
  - "where" → code navigation
"""

from __future__ import annotations

import re
from typing import Any

from src.core.logging import get_logger
from src.core.models import QuestionType, SearchStrategy, RetrievalPlan

logger = get_logger(__name__)

# Classification patterns — ordered by specificity
QUESTION_PATTERNS: list[tuple[QuestionType, list[str]]] = [
    (QuestionType.WHAT_BROKE, [
        r"\bwhat\s+broke\b",
        r"\bwhat\s+happened\b.*\b(?:incident|outage|down)\b",
        r"\bwhy\s+(?:is|was|did)\s+\w+\s+(?:down|broken|failing)\b",
        r"\broot\s+cause\b",
        r"\bpostmortem\b",
        r"\bincident\b",
        r"\boutage\b",
        r"\brollback\b",
    ]),
    (QuestionType.WHO, [
        r"\bwho\s+(?:knows|owns|built|wrote|maintains|created|is\s+responsible)\b",
        r"\bwho\s+(?:should\s+I|can\s+I)\s+(?:ask|talk\s+to|contact)\b",
        r"\bexpert\s+(?:in|on|for)\b",
        r"\bpoint\s+of\s+contact\b",
        r"\bwho\s+reviewed\b",
        r"\bwho\s+merged\b",
    ]),
    (QuestionType.WHY, [
        r"\bwhy\s+(?:did|does|do|was|were|is)\b",
        r"\bwhat\s+was\s+the\s+(?:reason|decision|rationale)\b",
        r"\bwhy\s+(?:not|isn't|don't|doesn't|didn't|wasn't)\b",
        r"\bdecision\s+(?:to|behind|for)\b",
        r"\bwhat\s+led\s+to\b",
        r"\bhistory\s+(?:of|behind)\b",
        r"\bcontext\s+(?:behind|on|for)\b",
    ]),
    (QuestionType.HOW, [
        r"\bhow\s+(?:do|does|did|can|should|to|is)\b",
        r"\bimplementation\s+(?:of|for)\b",
        r"\bexample\s+(?:of|for)\b",
        r"\bwhat's\s+the\s+(?:pattern|approach|way)\b",
        r"\bstep[\s-]by[\s-]step\b",
        r"\bhow\s+(?:it|this)\s+works\b",
        r"\bcode\s+(?:for|example)\b",
    ]),
    (QuestionType.WHERE, [
        r"\bwhere\s+(?:is|are|can\s+I\s+find|do)\b",
        r"\bwhich\s+(?:file|repo|service|module|package)\b",
        r"\bfind\s+(?:the|a)\s+(?:file|code|config|class|function)\b",
        r"\blocated\b",
        r"\bpath\s+(?:to|for|of)\b",
    ]),
    (QuestionType.WHAT_IS, [
        r"\bwhat\s+is\b",
        r"\bwhat\s+are\b",
        r"\bexplain\b",
        r"\bdescribe\b",
        r"\btell\s+me\s+about\b",
        r"\boverview\s+of\b",
    ]),
    (QuestionType.COMPARE, [
        r"\bcompare\b",
        r"\bdifference\s+between\b",
        r"\bvs\b",
        r"\bversus\b",
        r"\bpros\s+and\s+cons\b",
        r"\btrade[\s-]?off\b",
    ]),
    (QuestionType.STATUS, [
        r"\bstatus\s+(?:of|on)\b",
        r"\bprogress\s+(?:of|on)\b",
        r"\bcurrent\s+state\b",
        r"\bwhat's\s+(?:happening|going\s+on)\b",
        r"\bupdate\s+on\b",
        r"\bis\s+\w+\s+(?:done|complete|finished|deployed|shipped)\b",
    ]),
]


class QueryAnalyzer:
    """Analyzes and classifies incoming queries."""

    def analyze(self, query: str) -> RetrievalPlan:
        """
        Analyze a query and produce a retrieval plan.

        Returns a RetrievalPlan with:
          - question_type: classification of the query
          - search_strategies: ordered list of retrieval strategies to execute
        """
        question_type = self.classify(query)
        strategies = self._build_strategies(query, question_type)

        plan = RetrievalPlan(
            question_type=question_type,
            search_strategies=strategies,
        )

        logger.info(
            "Query analyzed",
            question_type=question_type.value,
            strategy_count=len(strategies),
            query_preview=query[:80],
        )

        return plan

    def classify(self, query: str) -> QuestionType:
        """Classify a query into a QuestionType using pattern matching."""
        query_lower = query.lower().strip()

        for qtype, patterns in QUESTION_PATTERNS:
            for pattern in patterns:
                if re.search(pattern, query_lower):
                    return qtype

        return QuestionType.GENERAL

    def _build_strategies(
        self, query: str, question_type: QuestionType
    ) -> list[SearchStrategy]:
        """Build a retrieval strategy plan based on question type."""
        strategies: list[SearchStrategy] = []

        # Every question gets a vector search
        strategies.append(SearchStrategy(
            strategy_type="vector",
            description="Semantic similarity search across all content",
            params={"query": query, "limit": 30},
            priority=10,
        ))

        # Type-specific strategies
        if question_type == QuestionType.WHY:
            strategies.extend([
                SearchStrategy(
                    strategy_type="vector",
                    description="Search for PR descriptions mentioning this topic (decisions live here)",
                    params={
                        "query": query,
                        "filters": {"source_type": "github_pr"},
                        "limit": 15,
                    },
                    priority=9,
                ),
                SearchStrategy(
                    strategy_type="vector",
                    description="Search Slack threads for decision discussions",
                    params={
                        "query": query,
                        "filters": {"source_type": "slack_thread"},
                        "limit": 10,
                    },
                    priority=8,
                ),
                SearchStrategy(
                    strategy_type="graph",
                    description="Trace decision chain through knowledge graph",
                    params={"query": query, "operation": "decision_chain"},
                    priority=7,
                ),
                SearchStrategy(
                    strategy_type="vector",
                    description="Search tickets for original requirements",
                    params={
                        "query": query,
                        "filters": {"source_type": "jira_ticket"},
                        "limit": 10,
                    },
                    priority=6,
                ),
            ])

        elif question_type == QuestionType.HOW:
            strategies.extend([
                SearchStrategy(
                    strategy_type="vector",
                    description="Search documentation for how-to guides",
                    params={
                        "query": query,
                        "filters": {"source_type": "document"},
                        "limit": 10,
                    },
                    priority=9,
                ),
                SearchStrategy(
                    strategy_type="vector",
                    description="Search PRs for implementation examples",
                    params={
                        "query": query,
                        "filters": {"source_type": "github_pr"},
                        "limit": 10,
                    },
                    priority=8,
                ),
                SearchStrategy(
                    strategy_type="keyword",
                    description="Full-text search for specific terms",
                    params={"query": query},
                    priority=5,
                ),
            ])

        elif question_type == QuestionType.WHO:
            strategies.extend([
                SearchStrategy(
                    strategy_type="graph",
                    description="Find experts via graph traversal (authored PRs, reviewed, discussed)",
                    params={"query": query, "operation": "find_experts"},
                    priority=10,  # Graph is primary for "who" questions
                ),
                SearchStrategy(
                    strategy_type="graph",
                    description="Get service overview (contributors, recent activity)",
                    params={"query": query, "operation": "service_overview"},
                    priority=8,
                ),
            ])

        elif question_type == QuestionType.WHAT_BROKE:
            strategies.extend([
                SearchStrategy(
                    strategy_type="vector",
                    description="Search Slack incident threads",
                    params={
                        "query": query,
                        "filters": {"source_type": "slack_thread"},
                        "limit": 15,
                    },
                    priority=9,
                ),
                SearchStrategy(
                    strategy_type="vector",
                    description="Search for rollback/hotfix PRs",
                    params={
                        "query": f"{query} rollback hotfix revert",
                        "filters": {"source_type": "github_pr"},
                        "limit": 10,
                    },
                    priority=8,
                ),
                SearchStrategy(
                    strategy_type="graph",
                    description="Find related incidents and their resolutions",
                    params={"query": query, "operation": "related_content"},
                    priority=7,
                ),
            ])

        elif question_type == QuestionType.WHERE:
            strategies.extend([
                SearchStrategy(
                    strategy_type="keyword",
                    description="Search for file paths and code locations",
                    params={"query": query},
                    priority=9,
                ),
                SearchStrategy(
                    strategy_type="vector",
                    description="Search documentation for code locations",
                    params={
                        "query": query,
                        "filters": {"source_type": "document"},
                        "limit": 10,
                    },
                    priority=7,
                ),
            ])

        elif question_type == QuestionType.COMPARE:
            strategies.extend([
                SearchStrategy(
                    strategy_type="vector",
                    description="Search for discussions comparing approaches",
                    params={"query": query, "limit": 20},
                    priority=9,
                ),
                SearchStrategy(
                    strategy_type="vector",
                    description="Search Slack for pros/cons discussions",
                    params={
                        "query": query,
                        "filters": {"source_type": "slack_thread"},
                        "limit": 10,
                    },
                    priority=8,
                ),
            ])

        # Sort by priority (descending)
        strategies.sort(key=lambda s: s.priority, reverse=True)

        return strategies

    def extract_key_entities(self, query: str) -> dict[str, list[str]]:
        """
        Extract key entities from a query for targeted retrieval.

        Returns dict with keys like "repos", "services", "people", "tickets".
        """
        entities: dict[str, list[str]] = {
            "repos": [],
            "services": [],
            "people": [],
            "tickets": [],
        }

        # Jira tickets
        for match in re.finditer(r"\b([A-Z]{2,10}-\d+)\b", query):
            entities["tickets"].append(match.group(1))

        # @mentions or "name said"
        for match in re.finditer(r"@(\w+)", query):
            entities["people"].append(match.group(1))

        # Service names (hyphenated terms ending in -service, -api, -worker, etc.)
        for match in re.finditer(
            r"\b([\w-]+-(?:service|api|worker|gateway|proxy|server|client|lib))\b",
            query,
            re.IGNORECASE,
        ):
            entities["services"].append(match.group(1))

        return entities
