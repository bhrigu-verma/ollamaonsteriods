"""
Jira Ingester — Tickets, epics, sprints, and comments.

Tickets tell you *what was decided*. When linked to PRs (which tell you
*how it was implemented*), you get a complete decision chain.

Supports:
  - Bulk import via REST API (JQL-based)
  - Real-time updates via webhooks
  - Epic → ticket hierarchy preservation
  - Comment thread ingestion
"""

from __future__ import annotations

import base64
from datetime import datetime
from typing import Any, AsyncIterator

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from src.core.config import get_settings
from src.core.exceptions import IngestionError
from src.core.logging import get_logger
from src.core.models import (
    EntityRef,
    IngestionEvent,
    Permission,
    SourceDocument,
    SourceType,
)
from src.ingestion.base import BaseIngester

logger = get_logger(__name__)


class JiraIngester(BaseIngester):
    """Ingest data from Jira."""

    def __init__(self, tenant_id: str):
        super().__init__(tenant_id=tenant_id, source_type=SourceType.JIRA_TICKET)
        settings = get_settings()
        self.base_url = settings.jira_base_url.rstrip("/")
        self.username = settings.jira_username
        self.api_token = settings.jira_api_token.get_secret_value()
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            auth_str = base64.b64encode(
                f"{self.username}:{self.api_token}".encode()
            ).decode()
            self._client = httpx.AsyncClient(
                base_url=f"{self.base_url}/rest/api/3",
                headers={
                    "Authorization": f"Basic {auth_str}",
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
                timeout=30.0,
            )
        return self._client

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    # ── Bulk Ingestion ───────────────────────────────────────────────────

    async def bulk_ingest(
        self,
        projects: list[str] | None = None,
        jql: str | None = None,
        since: datetime | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[SourceDocument]:
        """
        Bulk import tickets from Jira.

        Args:
            projects: List of Jira project keys (e.g., ["ENG", "PLATFORM"])
            jql: Custom JQL query (overrides projects)
            since: Only import tickets updated after this date
        """
        if jql is None:
            parts = []
            if projects:
                project_list = ", ".join(f'"{p}"' for p in projects)
                parts.append(f"project in ({project_list})")
            if since:
                parts.append(f'updated >= "{since.strftime("%Y-%m-%d")}"')
            jql = " AND ".join(parts) if parts else "ORDER BY updated DESC"

        self.logger.info("Bulk ingesting Jira tickets", jql=jql)

        start_at = 0
        max_results = 50

        while True:
            results = await self._search(jql, start_at=start_at, max_results=max_results)
            issues = results.get("issues", [])

            if not issues:
                break

            for issue in issues:
                yield await self._normalize_issue(issue)

                # Also ingest comments for each issue
                async for comment_doc in self._ingest_comments(issue):
                    yield comment_doc

            start_at += len(issues)
            if start_at >= results.get("total", 0):
                break

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, max=60))
    async def _search(
        self, jql: str, start_at: int = 0, max_results: int = 50
    ) -> dict[str, Any]:
        """Execute a JQL search."""
        response = await self.client.post(
            "/search",
            json={
                "jql": jql,
                "startAt": start_at,
                "maxResults": max_results,
                "fields": [
                    "summary",
                    "description",
                    "status",
                    "assignee",
                    "reporter",
                    "priority",
                    "labels",
                    "components",
                    "created",
                    "updated",
                    "resolved",
                    "issuetype",
                    "parent",
                    "subtasks",
                    "issuelinks",
                    "comment",
                    "fixVersions",
                    "sprint",
                ],
            },
        )
        response.raise_for_status()
        return response.json()

    async def _normalize_issue(self, issue: dict[str, Any]) -> SourceDocument:
        """Convert a Jira issue to a SourceDocument."""
        fields = issue.get("fields", {})
        key = issue["key"]

        # Build rich content
        content_parts = [
            f"# {key}: {fields.get('summary', '')}",
            "",
        ]

        # Description (Jira uses ADF — Atlassian Document Format)
        description = self._extract_text_from_adf(fields.get("description"))
        if description:
            content_parts.append(description)
            content_parts.append("")

        # Status and metadata
        status = (fields.get("status") or {}).get("name", "Unknown")
        issue_type = (fields.get("issuetype") or {}).get("name", "Unknown")
        priority = (fields.get("priority") or {}).get("name", "Unknown")

        content_parts.extend([
            f"**Type:** {issue_type}",
            f"**Status:** {status}",
            f"**Priority:** {priority}",
        ])

        assignee = (fields.get("assignee") or {}).get("displayName", "Unassigned")
        reporter = (fields.get("reporter") or {}).get("displayName", "Unknown")
        content_parts.extend([
            f"**Assignee:** {assignee}",
            f"**Reporter:** {reporter}",
        ])

        labels = fields.get("labels", [])
        if labels:
            content_parts.append(f"**Labels:** {', '.join(labels)}")

        components = [c["name"] for c in fields.get("components", [])]
        if components:
            content_parts.append(f"**Components:** {', '.join(components)}")

        # Extract linked entities
        linked_entities = self._extract_links(fields)

        # Determine project key for permissions
        project_key = key.split("-")[0]

        return SourceDocument(
            tenant_id=self.tenant_id,
            source_type=SourceType.JIRA_TICKET,
            source_id=key,
            source_url=f"{self.base_url}/browse/{key}",
            title=fields.get("summary", ""),
            content="\n".join(content_parts),
            author=reporter,
            created_at=datetime.fromisoformat(
                fields.get("created", datetime.utcnow().isoformat()).rstrip("Z")
            ),
            updated_at=datetime.fromisoformat(
                fields.get("updated", datetime.utcnow().isoformat()).rstrip("Z")
            ),
            metadata={
                "issue_type": issue_type,
                "status": status,
                "priority": priority,
                "assignee": assignee,
                "labels": labels,
                "components": components,
                "resolution": (fields.get("resolution") or {}).get("name"),
                "parent_key": (fields.get("parent") or {}).get("key"),
                "subtask_keys": [s["key"] for s in fields.get("subtasks", [])],
                "fix_versions": [v["name"] for v in fields.get("fixVersions", [])],
            },
            permissions=[
                Permission(
                    source_type=SourceType.JIRA_TICKET,
                    resource_id=project_key,
                )
            ],
            linked_entities=linked_entities,
        )

    async def _ingest_comments(
        self, issue: dict[str, Any]
    ) -> AsyncIterator[SourceDocument]:
        """Ingest comments for a Jira issue."""
        key = issue["key"]
        fields = issue.get("fields", {})
        comments = (fields.get("comment") or {}).get("comments", [])

        for comment in comments:
            body = self._extract_text_from_adf(comment.get("body"))
            if not body or len(body.strip()) < 10:
                continue

            author = (comment.get("author") or {}).get("displayName", "Unknown")
            project_key = key.split("-")[0]

            yield SourceDocument(
                tenant_id=self.tenant_id,
                source_type=SourceType.JIRA_TICKET,
                source_id=f"{key}#comment-{comment['id']}",
                source_url=f"{self.base_url}/browse/{key}?focusedCommentId={comment['id']}",
                title=f"Comment on {key}",
                content=f"Comment on {key} by {author}:\n\n{body}",
                author=author,
                created_at=datetime.fromisoformat(
                    comment.get("created", datetime.utcnow().isoformat()).rstrip("Z")
                ),
                metadata={
                    "issue_key": key,
                    "comment_id": comment["id"],
                },
                permissions=[
                    Permission(
                        source_type=SourceType.JIRA_TICKET,
                        resource_id=project_key,
                    )
                ],
                linked_entities=[
                    EntityRef(entity_type="ticket", entity_id=key)
                ],
            )

    # ── Webhooks ─────────────────────────────────────────────────────────

    async def handle_webhook(self, payload: dict[str, Any]) -> list[IngestionEvent]:
        """Process Jira webhook events."""
        webhook_event = payload.get("webhookEvent", "")
        issue_data = payload.get("issue")
        events: list[IngestionEvent] = []

        if issue_data and "issue" in webhook_event:
            doc = await self._normalize_issue(issue_data)

            event_type = "document_created" if "created" in webhook_event else "document_updated"

            events.append(
                IngestionEvent(
                    event_type=event_type,
                    tenant_id=self.tenant_id,
                    source_type=SourceType.JIRA_TICKET,
                    source_id=doc.source_id,
                    document=doc,
                )
            )

        return events

    async def verify_webhook(self, headers: dict[str, str], body: bytes) -> bool:
        """Jira webhooks use a shared secret in the URL — verify it here."""
        # Jira Cloud webhooks don't have HMAC verification by default.
        # In production, use a secret token in the webhook URL path.
        return True

    async def normalize(self, raw_data: dict[str, Any]) -> SourceDocument:
        return await self._normalize_issue(raw_data)

    # ── Helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def _extract_text_from_adf(adf: dict[str, Any] | None) -> str:
        """Extract plain text from Atlassian Document Format (ADF)."""
        if adf is None:
            return ""
        if isinstance(adf, str):
            return adf

        texts: list[str] = []

        def walk(node: dict[str, Any] | list[Any] | str) -> None:
            if isinstance(node, str):
                texts.append(node)
            elif isinstance(node, dict):
                if node.get("type") == "text":
                    texts.append(node.get("text", ""))
                for child in node.get("content", []):
                    walk(child)
            elif isinstance(node, list):
                for item in node:
                    walk(item)

        walk(adf)
        return " ".join(texts).strip()

    @staticmethod
    def _extract_links(fields: dict[str, Any]) -> list[EntityRef]:
        """Extract entity references from Jira issue fields."""
        refs: list[EntityRef] = []

        # Parent link
        parent = fields.get("parent")
        if parent:
            refs.append(
                EntityRef(
                    entity_type="ticket",
                    entity_id=parent["key"],
                    source="jira_parent",
                )
            )

        # Issue links
        for link in fields.get("issuelinks", []):
            inward = link.get("inwardIssue")
            outward = link.get("outwardIssue")
            link_type = link.get("type", {}).get("name", "related")

            if inward:
                refs.append(
                    EntityRef(
                        entity_type="ticket",
                        entity_id=inward["key"],
                        source=f"jira_link:{link_type}",
                    )
                )
            if outward:
                refs.append(
                    EntityRef(
                        entity_type="ticket",
                        entity_id=outward["key"],
                        source=f"jira_link:{link_type}",
                    )
                )

        # Subtasks
        for subtask in fields.get("subtasks", []):
            refs.append(
                EntityRef(
                    entity_type="ticket",
                    entity_id=subtask["key"],
                    source="jira_subtask",
                )
            )

        return refs

    async def test_connection(self) -> bool:
        try:
            response = await self.client.get("/myself")
            return response.status_code == 200
        except Exception:
            return False
