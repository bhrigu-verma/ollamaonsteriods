"""
GitHub Ingester — PRs, commits, issues, and repository metadata.

This is the highest-value data source. PR descriptions and review comments
contain the *why* behind engineering decisions — the most valuable data
in the entire system.

Supports:
  - Bulk historical import via REST API
  - Real-time updates via webhooks
  - Rate limit handling with exponential backoff
  - Pagination for large repositories
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime
from typing import Any, AsyncIterator

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from src.core.config import get_settings
from src.core.exceptions import IngestionError, RateLimitError, WebhookVerificationError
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


class GitHubIngester(BaseIngester):
    """Ingest data from GitHub repositories."""

    def __init__(self, tenant_id: str, access_token: str):
        super().__init__(tenant_id=tenant_id, source_type=SourceType.GITHUB_PR)
        self.access_token = access_token
        settings = get_settings()
        self.base_url = settings.github_api_base_url
        self.webhook_secret = settings.github_webhook_secret.get_secret_value()
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                headers={
                    "Authorization": f"Bearer {self.access_token}",
                    "Accept": "application/vnd.github.v3+json",
                    "X-GitHub-Api-Version": "2022-11-28",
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
        org: str | None = None,
        repos: list[str] | None = None,
        since: datetime | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[SourceDocument]:
        """
        Bulk import from GitHub. Ingest PRs, commits, and repo metadata.

        Args:
            org: GitHub org name (ingest all repos)
            repos: Specific repos as ["owner/repo", ...] (overrides org)
            since: Only ingest data created after this date
        """
        repo_list = repos or []

        if org and not repos:
            repo_list = await self._list_org_repos(org)
            self.logger.info("Found repos in org", org=org, count=len(repo_list))

        for repo_full_name in repo_list:
            self.logger.info("Ingesting repo", repo=repo_full_name)
            try:
                # Ingest PRs (highest value)
                async for doc in self._ingest_pull_requests(repo_full_name, since):
                    yield doc

                # Ingest PR review comments
                async for doc in self._ingest_pr_reviews(repo_full_name, since):
                    yield doc

                # Ingest issues
                async for doc in self._ingest_issues(repo_full_name, since):
                    yield doc

                # Ingest repo metadata (README, docs/)
                async for doc in self._ingest_repo_docs(repo_full_name):
                    yield doc

            except Exception as e:
                self.logger.error("Failed to ingest repo", repo=repo_full_name, error=str(e))
                # Continue with next repo — don't fail the whole batch
                continue

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, max=60))
    async def _api_get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """Make a GET request to GitHub API with retry and rate limit handling."""
        response = await self.client.get(path, params=params)

        if response.status_code == 403:
            # Check for rate limiting
            remaining = int(response.headers.get("X-RateLimit-Remaining", "1"))
            if remaining == 0:
                reset_at = int(response.headers.get("X-RateLimit-Reset", "0"))
                retry_after = max(reset_at - int(datetime.utcnow().timestamp()), 60)
                raise RateLimitError("github", retry_after=retry_after)

        if response.status_code == 404:
            return None

        response.raise_for_status()
        return response.json()

    async def _paginate(
        self, path: str, params: dict[str, Any] | None = None, max_pages: int = 100
    ) -> AsyncIterator[dict[str, Any]]:
        """Paginate through GitHub API results."""
        params = params or {}
        params.setdefault("per_page", 100)

        for page in range(1, max_pages + 1):
            params["page"] = page
            results = await self._api_get(path, params=params)

            if not results:
                break

            for item in results:
                yield item

            if len(results) < params["per_page"]:
                break

    async def _list_org_repos(self, org: str) -> list[str]:
        """List all repositories in an organization."""
        repos = []
        async for repo in self._paginate(f"/orgs/{org}/repos", {"type": "all"}):
            if not repo.get("archived", False):
                repos.append(repo["full_name"])
        return repos

    async def _ingest_pull_requests(
        self, repo: str, since: datetime | None = None
    ) -> AsyncIterator[SourceDocument]:
        """Ingest all pull requests for a repo."""
        params: dict[str, Any] = {"state": "all", "sort": "updated", "direction": "desc"}

        async for pr_data in self._paginate(f"/repos/{repo}/pulls", params):
            created_at = datetime.fromisoformat(pr_data["created_at"].rstrip("Z"))
            if since and created_at < since:
                continue

            yield await self._normalize_pr(repo, pr_data)

    async def _normalize_pr(self, repo: str, pr_data: dict[str, Any]) -> SourceDocument:
        """Convert a GitHub PR to a SourceDocument."""
        pr_number = pr_data["number"]

        # Build rich content: title + body + key metadata
        content_parts = [
            f"# PR #{pr_number}: {pr_data.get('title', '')}",
            "",
            pr_data.get("body", "") or "(no description)",
            "",
            f"**Author:** {pr_data['user']['login']}",
            f"**State:** {pr_data.get('state', 'unknown')}",
            f"**Merged:** {pr_data.get('merged_at', 'not merged')}",
            f"**Branch:** {pr_data.get('head', {}).get('ref', '')} → {pr_data.get('base', {}).get('ref', '')}",
        ]

        # Extract labels
        labels = [l["name"] for l in pr_data.get("labels", [])]
        if labels:
            content_parts.append(f"**Labels:** {', '.join(labels)}")

        # Extract linked entities from PR body
        linked_entities = self._extract_entity_refs(
            pr_data.get("body", "") or "", repo
        )

        return SourceDocument(
            tenant_id=self.tenant_id,
            source_type=SourceType.GITHUB_PR,
            source_id=f"{repo}#PR-{pr_number}",
            source_url=pr_data.get("html_url", ""),
            title=pr_data.get("title", ""),
            content="\n".join(content_parts),
            author=pr_data["user"]["login"],
            created_at=datetime.fromisoformat(pr_data["created_at"].rstrip("Z")),
            updated_at=datetime.fromisoformat(pr_data["updated_at"].rstrip("Z")),
            metadata={
                "pr_number": pr_number,
                "state": pr_data.get("state"),
                "merged": pr_data.get("merged_at") is not None,
                "merged_at": pr_data.get("merged_at"),
                "merged_by": (pr_data.get("merged_by") or {}).get("login"),
                "base_branch": pr_data.get("base", {}).get("ref"),
                "head_branch": pr_data.get("head", {}).get("ref"),
                "labels": labels,
                "additions": pr_data.get("additions", 0),
                "deletions": pr_data.get("deletions", 0),
                "changed_files": pr_data.get("changed_files", 0),
                "reviewers": [r["login"] for r in pr_data.get("requested_reviewers", [])],
            },
            permissions=[
                Permission(
                    source_type=SourceType.GITHUB_PR,
                    resource_id=repo,
                )
            ],
            linked_entities=linked_entities,
            raw_data=pr_data,
        )

    async def _ingest_pr_reviews(
        self, repo: str, since: datetime | None = None
    ) -> AsyncIterator[SourceDocument]:
        """Ingest PR review comments — where the real discussions happen."""
        params: dict[str, Any] = {"sort": "updated", "direction": "desc"}
        if since:
            params["since"] = since.isoformat()

        async for comment in self._paginate(f"/repos/{repo}/pulls/comments", params):
            pr_url = comment.get("pull_request_url", "")
            pr_number = pr_url.rstrip("/").split("/")[-1] if pr_url else "unknown"

            yield SourceDocument(
                tenant_id=self.tenant_id,
                source_type=SourceType.GITHUB_PR,
                source_id=f"{repo}#PR-{pr_number}#review-{comment['id']}",
                source_url=comment.get("html_url", ""),
                title=f"Review comment on PR #{pr_number}",
                content=comment.get("body", ""),
                author=comment["user"]["login"],
                created_at=datetime.fromisoformat(comment["created_at"].rstrip("Z")),
                updated_at=datetime.fromisoformat(comment["updated_at"].rstrip("Z")),
                metadata={
                    "pr_number": pr_number,
                    "comment_type": "review",
                    "path": comment.get("path"),
                    "diff_hunk": comment.get("diff_hunk"),
                    "in_reply_to_id": comment.get("in_reply_to_id"),
                },
                permissions=[
                    Permission(source_type=SourceType.GITHUB_PR, resource_id=repo)
                ],
                linked_entities=[
                    EntityRef(entity_type="pr", entity_id=f"{repo}#PR-{pr_number}")
                ],
            )

    async def _ingest_issues(
        self, repo: str, since: datetime | None = None
    ) -> AsyncIterator[SourceDocument]:
        """Ingest GitHub issues (not PRs)."""
        params: dict[str, Any] = {"state": "all", "sort": "updated", "direction": "desc"}
        if since:
            params["since"] = since.isoformat()

        async for issue in self._paginate(f"/repos/{repo}/issues", params):
            # Skip PRs (GitHub API returns PRs as issues too)
            if "pull_request" in issue:
                continue

            yield SourceDocument(
                tenant_id=self.tenant_id,
                source_type=SourceType.GITHUB_ISSUE,
                source_id=f"{repo}#issue-{issue['number']}",
                source_url=issue.get("html_url", ""),
                title=issue.get("title", ""),
                content=issue.get("body", "") or "",
                author=issue["user"]["login"],
                created_at=datetime.fromisoformat(issue["created_at"].rstrip("Z")),
                updated_at=datetime.fromisoformat(issue["updated_at"].rstrip("Z")),
                metadata={
                    "issue_number": issue["number"],
                    "state": issue.get("state"),
                    "labels": [l["name"] for l in issue.get("labels", [])],
                },
                permissions=[
                    Permission(source_type=SourceType.GITHUB_ISSUE, resource_id=repo)
                ],
                linked_entities=self._extract_entity_refs(
                    issue.get("body", "") or "", repo
                ),
            )

    async def _ingest_repo_docs(self, repo: str) -> AsyncIterator[SourceDocument]:
        """Ingest README and docs/ folder from a repo."""
        # README
        readme_data = await self._api_get(f"/repos/{repo}/readme")
        if readme_data:
            import base64

            content = base64.b64decode(readme_data.get("content", "")).decode("utf-8", errors="replace")
            yield SourceDocument(
                tenant_id=self.tenant_id,
                source_type=SourceType.DOCUMENT,
                source_id=f"{repo}#README",
                source_url=readme_data.get("html_url", ""),
                title=f"README — {repo}",
                content=content,
                author="",
                created_at=datetime.utcnow(),  # README doesn't have a created date
                metadata={"file_path": "README.md", "repo": repo},
                permissions=[
                    Permission(source_type=SourceType.DOCUMENT, resource_id=repo)
                ],
            )

        # docs/ folder
        docs_contents = await self._api_get(f"/repos/{repo}/contents/docs")
        if docs_contents and isinstance(docs_contents, list):
            for item in docs_contents:
                if item.get("type") == "file" and item["name"].endswith((".md", ".rst", ".txt")):
                    file_data = await self._api_get(item["url"])
                    if file_data and "content" in file_data:
                        import base64

                        content = base64.b64decode(file_data["content"]).decode(
                            "utf-8", errors="replace"
                        )
                        yield SourceDocument(
                            tenant_id=self.tenant_id,
                            source_type=SourceType.DOCUMENT,
                            source_id=f"{repo}#docs/{item['name']}",
                            source_url=item.get("html_url", ""),
                            title=f"{item['name']} — {repo}",
                            content=content,
                            author="",
                            created_at=datetime.utcnow(),
                            metadata={
                                "file_path": f"docs/{item['name']}",
                                "repo": repo,
                            },
                            permissions=[
                                Permission(
                                    source_type=SourceType.DOCUMENT,
                                    resource_id=repo,
                                )
                            ],
                        )

    # ── Webhooks ─────────────────────────────────────────────────────────

    async def verify_webhook(self, headers: dict[str, str], body: bytes) -> bool:
        """Verify GitHub webhook signature (HMAC-SHA256)."""
        signature = headers.get("X-Hub-Signature-256", "")
        if not signature or not self.webhook_secret:
            return False

        expected = "sha256=" + hmac.new(
            self.webhook_secret.encode(),
            body,
            hashlib.sha256,
        ).hexdigest()

        return hmac.compare_digest(signature, expected)

    async def handle_webhook(self, payload: dict[str, Any]) -> list[IngestionEvent]:
        """Process GitHub webhook events."""
        action = payload.get("action", "")
        events: list[IngestionEvent] = []

        # PR opened / updated / merged
        if "pull_request" in payload:
            pr_data = payload["pull_request"]
            repo = payload["repository"]["full_name"]
            doc = await self._normalize_pr(repo, pr_data)

            event_type = {
                "opened": "document_created",
                "synchronize": "document_updated",
                "closed": "document_updated",
                "edited": "document_updated",
            }.get(action, "document_updated")

            events.append(
                IngestionEvent(
                    event_type=event_type,
                    tenant_id=self.tenant_id,
                    source_type=SourceType.GITHUB_PR,
                    source_id=doc.source_id,
                    document=doc,
                )
            )

        # Issue comment (on PRs too)
        if "comment" in payload and "issue" in payload:
            comment = payload["comment"]
            issue = payload["issue"]
            repo = payload["repository"]["full_name"]

            is_pr = "pull_request" in issue
            source_type = SourceType.GITHUB_PR if is_pr else SourceType.GITHUB_ISSUE
            prefix = "PR" if is_pr else "issue"

            doc = SourceDocument(
                tenant_id=self.tenant_id,
                source_type=source_type,
                source_id=f"{repo}#{prefix}-{issue['number']}#comment-{comment['id']}",
                source_url=comment.get("html_url", ""),
                title=f"Comment on {prefix} #{issue['number']}",
                content=comment.get("body", ""),
                author=comment["user"]["login"],
                created_at=datetime.fromisoformat(comment["created_at"].rstrip("Z")),
                metadata={
                    "issue_number": issue["number"],
                    "is_pr": is_pr,
                    "comment_id": comment["id"],
                },
                permissions=[
                    Permission(source_type=source_type, resource_id=repo)
                ],
            )

            events.append(
                IngestionEvent(
                    event_type="document_created" if action == "created" else "document_updated",
                    tenant_id=self.tenant_id,
                    source_type=source_type,
                    source_id=doc.source_id,
                    document=doc,
                )
            )

        return events

    async def normalize(self, raw_data: dict[str, Any]) -> SourceDocument:
        """Normalize raw GitHub data (dispatch to specific normalizer)."""
        if "pull_request" in raw_data:
            return await self._normalize_pr(
                raw_data["repository"]["full_name"],
                raw_data["pull_request"],
            )
        raise IngestionError("github", "Unknown data format")

    # ── Entity Extraction ────────────────────────────────────────────────

    @staticmethod
    def _extract_entity_refs(text: str, repo: str) -> list[EntityRef]:
        """Extract entity references from text (PR numbers, ticket IDs, etc.)."""
        import re

        refs: list[EntityRef] = []

        # PR/issue references: #123 or owner/repo#123
        for match in re.finditer(r"(?:(\w+/\w+))?#(\d+)", text):
            ref_repo = match.group(1) or repo
            number = match.group(2)
            refs.append(
                EntityRef(
                    entity_type="pr_or_issue",
                    entity_id=f"{ref_repo}#{number}",
                    source="text_extraction",
                )
            )

        # Jira ticket references: PROJ-123
        for match in re.finditer(r"\b([A-Z]{2,10}-\d+)\b", text):
            refs.append(
                EntityRef(
                    entity_type="ticket",
                    entity_id=match.group(1),
                    source="text_extraction",
                )
            )

        # @mentions
        for match in re.finditer(r"@(\w+)", text):
            refs.append(
                EntityRef(
                    entity_type="person",
                    entity_id=match.group(1),
                    source="text_extraction",
                    confidence=0.8,
                )
            )

        return refs

    async def test_connection(self) -> bool:
        """Verify GitHub API access."""
        try:
            result = await self._api_get("/user")
            return result is not None
        except Exception:
            return False
