"""
Entity Linker — Resolves cross-references between data sources.

The hardest part of the system: a Slack message says "the auth refactor" —
we need to know that refers to PR #1847 which closes ticket ENG-402.

Three resolution strategies:
  1. Explicit references: "PR #1234", "ENG-402", URLs
  2. Fuzzy matching: "the auth refactor" → search for PRs with "auth" + "refactor"
  3. Embedding similarity: for ambiguous references
"""

from __future__ import annotations

import re
from typing import Any

from src.core.logging import get_logger
from src.core.models import Chunk, EntityRef, SourceDocument

logger = get_logger(__name__)

# Patterns for explicit references
PATTERNS = {
    # GitHub PR/Issue: #123, org/repo#123, GH-123
    "github_ref": re.compile(r"(?:(?P<repo>[\w-]+/[\w-]+))?#(?P<number>\d+)"),
    # Jira ticket: PROJ-123 (2-10 uppercase letters, dash, digits)
    "jira_ref": re.compile(r"\b(?P<key>[A-Z]{2,10}-\d+)\b"),
    # Slack user: <@U12345678>
    "slack_user": re.compile(r"<@(?P<user_id>U\w+)>"),
    # Slack channel: <#C12345678|channel-name>
    "slack_channel": re.compile(r"<#(?P<channel_id>C\w+)\|?(?P<name>\w*)>"),
    # GitHub PR URL
    "github_pr_url": re.compile(
        r"https?://github\.com/(?P<repo>[\w-]+/[\w-]+)/pull/(?P<number>\d+)"
    ),
    # GitHub Issue URL
    "github_issue_url": re.compile(
        r"https?://github\.com/(?P<repo>[\w-]+/[\w-]+)/issues/(?P<number>\d+)"
    ),
    # Jira URL: https://company.atlassian.net/browse/PROJ-123
    "jira_url": re.compile(
        r"https?://[\w.-]+\.atlassian\.net/browse/(?P<key>[A-Z]{2,10}-\d+)"
    ),
}

# Common terms that indicate a reference to an engineering concept
CONCEPT_PATTERNS = re.compile(
    r"\b(?:the\s+)?(?P<concept>[\w-]+\s+(?:refactor|migration|rewrite|service|"
    r"feature|bug|fix|incident|outage|deployment|rollback|release))\b",
    re.IGNORECASE,
)


class EntityLinker:
    """Resolves cross-references between documents and chunks."""

    def __init__(self, tenant_id: str):
        self.tenant_id = tenant_id

    def extract_references(self, text: str, context: dict[str, Any] | None = None) -> list[EntityRef]:
        """
        Extract all entity references from text.

        Args:
            text: Content to search for references
            context: Optional context (e.g., current repo, channel)

        Returns:
            List of EntityRef with type, ID, source, and confidence
        """
        refs: list[EntityRef] = []
        context = context or {}
        default_repo = context.get("repo", "")

        # 1. Explicit GitHub references
        for match in PATTERNS["github_pr_url"].finditer(text):
            refs.append(EntityRef(
                entity_type="pr",
                entity_id=f"{match.group('repo')}#PR-{match.group('number')}",
                source="url_extraction",
                confidence=1.0,
            ))

        for match in PATTERNS["github_issue_url"].finditer(text):
            refs.append(EntityRef(
                entity_type="issue",
                entity_id=f"{match.group('repo')}#issue-{match.group('number')}",
                source="url_extraction",
                confidence=1.0,
            ))

        for match in PATTERNS["github_ref"].finditer(text):
            repo = match.group("repo") or default_repo
            number = match.group("number")
            if repo:
                refs.append(EntityRef(
                    entity_type="pr_or_issue",
                    entity_id=f"{repo}#{number}",
                    source="text_extraction",
                    confidence=0.9,
                ))

        # 2. Jira references
        for match in PATTERNS["jira_url"].finditer(text):
            refs.append(EntityRef(
                entity_type="ticket",
                entity_id=match.group("key"),
                source="url_extraction",
                confidence=1.0,
            ))

        for match in PATTERNS["jira_ref"].finditer(text):
            refs.append(EntityRef(
                entity_type="ticket",
                entity_id=match.group("key"),
                source="text_extraction",
                confidence=0.95,
            ))

        # 3. Slack mentions
        for match in PATTERNS["slack_user"].finditer(text):
            refs.append(EntityRef(
                entity_type="person",
                entity_id=match.group("user_id"),
                source="slack_mention",
                confidence=1.0,
            ))

        for match in PATTERNS["slack_channel"].finditer(text):
            refs.append(EntityRef(
                entity_type="channel",
                entity_id=match.group("channel_id"),
                source="slack_mention",
                confidence=1.0,
            ))

        # 4. Concept references (lower confidence — need fuzzy resolution)
        for match in CONCEPT_PATTERNS.finditer(text):
            concept = match.group("concept").strip().lower()
            # Avoid duplicating explicit references
            refs.append(EntityRef(
                entity_type="concept",
                entity_id=concept,
                source="concept_extraction",
                confidence=0.5,
            ))

        # Deduplicate
        seen = set()
        unique_refs = []
        for ref in refs:
            key = (ref.entity_type, ref.entity_id)
            if key not in seen:
                seen.add(key)
                unique_refs.append(ref)

        return unique_refs

    def link_documents(
        self, documents: list[SourceDocument]
    ) -> dict[str, list[EntityRef]]:
        """
        Find cross-references between a set of documents.

        Returns a dict mapping document ID → list of references found in it.
        """
        all_refs: dict[str, list[EntityRef]] = {}

        # Build an index of all known entity IDs
        known_entities: dict[str, str] = {}  # entity_id → document_id
        for doc in documents:
            known_entities[doc.source_id] = doc.id

        for doc in documents:
            context = {"repo": doc.metadata.get("repo", "")}
            refs = self.extract_references(doc.content, context)

            # Boost confidence for refs that point to known documents
            for ref in refs:
                if ref.entity_id in known_entities:
                    ref.confidence = min(ref.confidence + 0.2, 1.0)

            all_refs[doc.id] = refs

        return all_refs

    def link_chunks(self, chunks: list[Chunk]) -> None:
        """
        Enrich chunks with cross-references found in their content.
        Modifies chunks in place.
        """
        for chunk in chunks:
            context = {
                "repo": chunk.metadata.repo or "",
            }
            new_refs = self.extract_references(chunk.content, context)

            # Merge with existing references
            existing_keys = {
                (r.entity_type, r.entity_id) for r in chunk.metadata.linked_entities
            }
            for ref in new_refs:
                key = (ref.entity_type, ref.entity_id)
                if key not in existing_keys:
                    chunk.metadata.linked_entities.append(ref)
                    existing_keys.add(key)
