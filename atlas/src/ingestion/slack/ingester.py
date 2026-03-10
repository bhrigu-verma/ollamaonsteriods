"""
Slack Ingester — Channels, threads, and decision discussions.

The hardest ingester. Slack has two types of valuable content:
  1. Decision threads — "should we use X or Y?" → discussion → decision
  2. Incident threads — what broke, how fixed, root cause

We index channels selectively — #engineering, #architecture, #incidents.
Full threads are kept as atomic units (never split a thread).
"""

from __future__ import annotations

import hashlib
import hmac
import time
from datetime import datetime
from typing import Any, AsyncIterator

from slack_sdk.web.async_client import AsyncWebClient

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


class SlackIngester(BaseIngester):
    """Ingest data from Slack channels and threads."""

    def __init__(self, tenant_id: str):
        super().__init__(tenant_id=tenant_id, source_type=SourceType.SLACK_THREAD)
        settings = get_settings()
        self.bot_token = settings.slack_bot_token.get_secret_value()
        self.signing_secret = settings.slack_signing_secret.get_secret_value()
        self.allowed_channels = settings.slack_allowed_channels
        self.client = AsyncWebClient(token=self.bot_token)

    # ── Bulk Ingestion ───────────────────────────────────────────────────

    async def bulk_ingest(
        self,
        channel_names: list[str] | None = None,
        since: datetime | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[SourceDocument]:
        """
        Bulk import from Slack. Fetches channel history and threads.

        Args:
            channel_names: Channel names to ingest (defaults to allowed_channels)
            since: Only ingest messages after this date
        """
        channels = channel_names or self.allowed_channels
        oldest = str(since.timestamp()) if since else "0"

        # Resolve channel names to IDs
        channel_map = await self._resolve_channel_ids(channels)

        for channel_name, channel_id in channel_map.items():
            self.logger.info("Ingesting Slack channel", channel=channel_name)

            try:
                async for doc in self._ingest_channel(
                    channel_id, channel_name, oldest
                ):
                    yield doc
            except Exception as e:
                self.logger.error(
                    "Failed to ingest channel",
                    channel=channel_name,
                    error=str(e),
                )
                continue

    async def _resolve_channel_ids(
        self, channel_names: list[str]
    ) -> dict[str, str]:
        """Resolve channel names to Slack channel IDs."""
        channel_map: dict[str, str] = {}
        cursor = None

        while True:
            response = await self.client.conversations_list(
                types="public_channel,private_channel",
                limit=200,
                cursor=cursor,
            )

            for channel in response.get("channels", []):
                name = channel["name"]
                if name in channel_names:
                    channel_map[name] = channel["id"]

            cursor = response.get("response_metadata", {}).get("next_cursor")
            if not cursor:
                break

        return channel_map

    async def _ingest_channel(
        self, channel_id: str, channel_name: str, oldest: str = "0"
    ) -> AsyncIterator[SourceDocument]:
        """Ingest all messages and threads from a channel."""
        cursor = None

        while True:
            response = await self.client.conversations_history(
                channel=channel_id,
                oldest=oldest,
                limit=200,
                cursor=cursor,
            )

            messages = response.get("messages", [])

            for message in messages:
                # Skip bot messages and joins/leaves
                if message.get("subtype") in (
                    "bot_message",
                    "channel_join",
                    "channel_leave",
                    "channel_topic",
                    "channel_purpose",
                ):
                    continue

                # If this message has a thread, fetch the full thread
                if message.get("thread_ts") == message.get("ts") and int(
                    message.get("reply_count", 0)
                ) > 0:
                    thread_doc = await self._ingest_thread(
                        channel_id, channel_name, message
                    )
                    if thread_doc:
                        yield thread_doc
                elif not message.get("thread_ts"):
                    # Standalone message (not part of a thread)
                    # Only index substantial messages (>50 chars)
                    text = message.get("text", "")
                    if len(text) > 50:
                        yield self._normalize_message(
                            channel_id, channel_name, message
                        )

            cursor = response.get("response_metadata", {}).get("next_cursor")
            if not cursor:
                break

    async def _ingest_thread(
        self,
        channel_id: str,
        channel_name: str,
        parent_message: dict[str, Any],
    ) -> SourceDocument | None:
        """Ingest a full Slack thread as a single document."""
        thread_ts = parent_message["ts"]

        response = await self.client.conversations_replies(
            channel=channel_id,
            ts=thread_ts,
            limit=200,
        )

        messages = response.get("messages", [])
        if len(messages) < 2:
            # Thread with no replies — treat as standalone message
            text = parent_message.get("text", "")
            if len(text) > 50:
                return self._normalize_message(channel_id, channel_name, parent_message)
            return None

        # Build thread content
        thread_parts: list[str] = []
        authors: set[str] = set()
        all_entity_refs: list[EntityRef] = []

        for msg in messages:
            user = msg.get("user", "unknown")
            text = msg.get("text", "")
            ts = float(msg.get("ts", 0))
            dt = datetime.fromtimestamp(ts)

            authors.add(user)
            thread_parts.append(
                f"[{dt.strftime('%Y-%m-%d %H:%M')}] @{user}: {text}"
            )

            # Extract entity references from each message
            refs = self._extract_entity_refs(text)
            all_entity_refs.extend(refs)

        # Determine if this is a "valuable" thread
        # Decision threads and incident threads are gold
        full_text = "\n".join(thread_parts)
        if len(full_text) < 100:
            return None

        parent_ts = float(parent_message.get("ts", 0))
        created_at = datetime.fromtimestamp(parent_ts)

        last_msg_ts = float(messages[-1].get("ts", parent_ts))
        updated_at = datetime.fromtimestamp(last_msg_ts)

        return SourceDocument(
            tenant_id=self.tenant_id,
            source_type=SourceType.SLACK_THREAD,
            source_id=f"slack:{channel_id}:{thread_ts}",
            source_url=self._build_thread_url(channel_id, thread_ts),
            title=f"Thread in #{channel_name}: {parent_message.get('text', '')[:100]}",
            content=full_text,
            author=parent_message.get("user", "unknown"),
            created_at=created_at,
            updated_at=updated_at,
            metadata={
                "channel_id": channel_id,
                "channel_name": channel_name,
                "thread_ts": thread_ts,
                "reply_count": len(messages) - 1,
                "participants": list(authors),
                "is_decision_thread": self._is_decision_thread(full_text),
                "is_incident_thread": self._is_incident_thread(full_text, channel_name),
            },
            permissions=[
                Permission(
                    source_type=SourceType.SLACK_THREAD,
                    resource_id=channel_id,
                )
            ],
            linked_entities=all_entity_refs,
        )

    def _normalize_message(
        self,
        channel_id: str,
        channel_name: str,
        message: dict[str, Any],
    ) -> SourceDocument:
        """Normalize a standalone Slack message."""
        ts = float(message.get("ts", 0))
        created_at = datetime.fromtimestamp(ts)

        return SourceDocument(
            tenant_id=self.tenant_id,
            source_type=SourceType.SLACK_MESSAGE,
            source_id=f"slack:{channel_id}:{message['ts']}",
            source_url=self._build_message_url(channel_id, message["ts"]),
            title=f"Message in #{channel_name}",
            content=message.get("text", ""),
            author=message.get("user", "unknown"),
            created_at=created_at,
            metadata={
                "channel_id": channel_id,
                "channel_name": channel_name,
                "ts": message["ts"],
                "reactions": [
                    {"name": r["name"], "count": r["count"]}
                    for r in message.get("reactions", [])
                ],
            },
            permissions=[
                Permission(
                    source_type=SourceType.SLACK_MESSAGE,
                    resource_id=channel_id,
                )
            ],
            linked_entities=self._extract_entity_refs(message.get("text", "")),
        )

    # ── Webhooks (Slack Events API) ──────────────────────────────────────

    async def handle_webhook(self, payload: dict[str, Any]) -> list[IngestionEvent]:
        """Process Slack Events API events."""
        event = payload.get("event", {})
        event_type = event.get("type", "")
        events: list[IngestionEvent] = []

        if event_type == "message" and not event.get("subtype"):
            channel_id = event.get("channel", "")

            # Check if this channel is in our allowed list
            # (would need to resolve name, but for webhooks we check by ID)

            if event.get("thread_ts"):
                # Message in a thread — re-ingest the full thread
                # (We need the channel name — cache this mapping)
                pass  # TODO: implement thread re-ingestion on webhook
            else:
                doc = self._normalize_message(
                    channel_id=channel_id,
                    channel_name="",  # TODO: resolve from cache
                    message=event,
                )
                events.append(
                    IngestionEvent(
                        event_type="document_created",
                        tenant_id=self.tenant_id,
                        source_type=SourceType.SLACK_MESSAGE,
                        source_id=doc.source_id,
                        document=doc,
                    )
                )

        return events

    async def verify_webhook(self, headers: dict[str, str], body: bytes) -> bool:
        """Verify Slack request signature."""
        timestamp = headers.get("X-Slack-Request-Timestamp", "")
        signature = headers.get("X-Slack-Signature", "")

        if not timestamp or not signature:
            return False

        # Reject requests older than 5 minutes (replay attack prevention)
        if abs(time.time() - int(timestamp)) > 300:
            return False

        sig_basestring = f"v0:{timestamp}:{body.decode('utf-8')}"
        expected = (
            "v0="
            + hmac.new(
                self.signing_secret.encode(),
                sig_basestring.encode(),
                hashlib.sha256,
            ).hexdigest()
        )

        return hmac.compare_digest(signature, expected)

    async def normalize(self, raw_data: dict[str, Any]) -> SourceDocument:
        return self._normalize_message(
            channel_id=raw_data.get("channel", ""),
            channel_name=raw_data.get("channel_name", ""),
            message=raw_data,
        )

    # ── Helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def _extract_entity_refs(text: str) -> list[EntityRef]:
        """Extract entity references from Slack message text."""
        import re

        refs: list[EntityRef] = []

        # PR references: PR #123, PR-123, pull/123
        for match in re.finditer(r"(?:PR\s*[#-]?|pull/)(\d+)", text, re.IGNORECASE):
            refs.append(
                EntityRef(
                    entity_type="pr",
                    entity_id=f"PR-{match.group(1)}",
                    source="slack_text",
                    confidence=0.7,
                )
            )

        # Jira tickets: PROJ-123
        for match in re.finditer(r"\b([A-Z]{2,10}-\d+)\b", text):
            refs.append(
                EntityRef(
                    entity_type="ticket",
                    entity_id=match.group(1),
                    source="slack_text",
                )
            )

        # Slack user mentions: <@U12345>
        for match in re.finditer(r"<@(U\w+)>", text):
            refs.append(
                EntityRef(
                    entity_type="person",
                    entity_id=match.group(1),
                    source="slack_mention",
                )
            )

        # Slack channel mentions: <#C12345|channel-name>
        for match in re.finditer(r"<#(C\w+)\|?(\w*)>", text):
            refs.append(
                EntityRef(
                    entity_type="channel",
                    entity_id=match.group(1),
                    source="slack_mention",
                )
            )

        # URLs (GitHub PRs, Jira tickets)
        for match in re.finditer(
            r"https?://github\.com/(\S+)/pull/(\d+)", text
        ):
            refs.append(
                EntityRef(
                    entity_type="pr",
                    entity_id=f"{match.group(1)}#PR-{match.group(2)}",
                    source="slack_url",
                )
            )

        return refs

    @staticmethod
    def _is_decision_thread(text: str) -> bool:
        """Heuristic: does this thread look like it contains a decision?"""
        decision_signals = [
            "should we",
            "let's go with",
            "decided to",
            "decision:",
            "we agreed",
            "approach",
            "proposal",
            "rfc",
            "trade-off",
            "tradeoff",
            "pros and cons",
            "option a",
            "option b",
            "vote",
            "consensus",
            "let's use",
            "migrate to",
            "switch to",
            "deprecate",
        ]
        text_lower = text.lower()
        return any(signal in text_lower for signal in decision_signals)

    @staticmethod
    def _is_incident_thread(text: str, channel_name: str) -> bool:
        """Heuristic: does this thread look like an incident discussion?"""
        if "incident" in channel_name.lower():
            return True

        incident_signals = [
            "outage",
            "incident",
            "postmortem",
            "post-mortem",
            "root cause",
            "rca",
            "downtime",
            "pagerduty",
            "on-call",
            "rollback",
            "hotfix",
            "p0",
            "p1",
            "sev1",
            "sev2",
            "is down",
            "not working",
            "broken",
            "alert firing",
        ]
        text_lower = text.lower()
        return sum(1 for s in incident_signals if s in text_lower) >= 2

    @staticmethod
    def _build_thread_url(channel_id: str, thread_ts: str) -> str:
        """Build a Slack deep link to a thread."""
        ts_formatted = thread_ts.replace(".", "")
        return f"https://slack.com/archives/{channel_id}/p{ts_formatted}"

    @staticmethod
    def _build_message_url(channel_id: str, message_ts: str) -> str:
        """Build a Slack deep link to a message."""
        ts_formatted = message_ts.replace(".", "")
        return f"https://slack.com/archives/{channel_id}/p{ts_formatted}"

    async def test_connection(self) -> bool:
        try:
            response = await self.client.auth_test()
            return response.get("ok", False)
        except Exception:
            return False
