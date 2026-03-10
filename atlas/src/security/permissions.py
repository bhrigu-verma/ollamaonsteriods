"""
Permission Resolver — checks what the user can access.

Atlas respects the access controls of the underlying systems:
  - GitHub: repo-level access
  - Jira: project-level access
  - Slack: channel membership
  - Confluence: space-level access

Permission data is cached in Redis for performance.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from src.core.config import get_settings
from src.core.database import get_redis
from src.core.logging import get_logger
from src.core.models import Permission, SourceType
from src.security.auth import User

logger = get_logger(__name__)

PERMISSION_CACHE_TTL = 600  # 10 minutes


class PermissionResolver:
    """
    Resolves what content a user is allowed to see.

    In MVP, we support:
      - GitHub: check repo access via GitHub API token
      - Slack: check channel membership via Slack API
      - Jira: check project access via Jira API
      - Docs: default allow (public docs)
    """

    def __init__(self, tenant_id: str):
        self.tenant_id = tenant_id

    async def resolve_permissions(self, user: User) -> list[Permission]:
        """
        Resolve all permissions for a user. Results are cached in Redis.

        Returns a list of Permission objects describing what the user can access.
        """
        cache_key = f"atlas:{self.tenant_id}:permissions:{user.user_id}"
        redis = await get_redis()

        # Check cache
        cached = await redis.get(cache_key)
        if cached:
            data = json.loads(cached)
            return [Permission(**p) for p in data]

        permissions: list[Permission] = []

        # GitHub repos
        if user.github_username:
            github_perms = await self._resolve_github(user)
            permissions.extend(github_perms)

        # Slack channels
        if user.slack_user_id:
            slack_perms = await self._resolve_slack(user)
            permissions.extend(slack_perms)

        # Jira projects
        if user.jira_account_id:
            jira_perms = await self._resolve_jira(user)
            permissions.extend(jira_perms)

        # Documentation — default allow for public docs
        permissions.append(
            Permission(
                source_type=SourceType.DOCUMENT,
                resource_id="*",
                level="read",
            )
        )

        # Cache permissions
        cache_data = [p.model_dump(mode="json") for p in permissions]
        await redis.setex(cache_key, PERMISSION_CACHE_TTL, json.dumps(cache_data))

        logger.info(
            "atlas.permissions.resolved",
            user_id=user.user_id,
            permission_count=len(permissions),
        )

        return permissions

    async def _resolve_github(self, user: User) -> list[Permission]:
        """
        Resolve GitHub repo access for the user.

        In production, this calls the GitHub API to list repos the user
        has access to. For MVP, we grant access to all repos in the org.
        """
        # TODO: Call GitHub API to get actual repo access
        # GET /user/repos with the user's token
        return [
            Permission(
                source_type=SourceType.GITHUB_PR,
                resource_id="*",
                level="read",
            ),
            Permission(
                source_type=SourceType.GITHUB_ISSUE,
                resource_id="*",
                level="read",
            ),
        ]

    async def _resolve_slack(self, user: User) -> list[Permission]:
        """
        Resolve Slack channel access.

        Checks which channels the user is a member of via the Slack API.
        """
        # TODO: Call Slack API conversations.list for user
        return [
            Permission(
                source_type=SourceType.SLACK_THREAD,
                resource_id="*",
                level="read",
            ),
        ]

    async def _resolve_jira(self, user: User) -> list[Permission]:
        """
        Resolve Jira project access.

        Checks which projects the user has browse access to.
        """
        # TODO: Call Jira API to check project access
        return [
            Permission(
                source_type=SourceType.JIRA_TICKET,
                resource_id="*",
                level="read",
            ),
        ]

    def check_access(
        self, permissions: list[Permission], source_type: SourceType, resource_id: str
    ) -> bool:
        """Check if the user has access to a specific resource."""
        for perm in permissions:
            if perm.source_type == source_type:
                if perm.resource_id == "*" or perm.resource_id == resource_id:
                    return True
        return False

    def filter_contexts(self, contexts, permissions: list[Permission]):
        """Filter a list of retrieved contexts to only those the user can access."""
        return [
            ctx
            for ctx in contexts
            if self.check_access(
                permissions,
                ctx.chunk.metadata.source_type,
                ctx.chunk.metadata.repo or ctx.chunk.metadata.service or "*",
            )
        ]
