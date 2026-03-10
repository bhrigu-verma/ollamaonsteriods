"""
Atlas Slack Bot — Slack Bolt application.

Handles:
  /atlas <question>  — slash command to ask Atlas
  @Atlas <question>  — app mention in channels
  DMs                — direct messages to the bot

Responses are threaded with citations formatted in mrkdwn.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from slack_bolt.async_app import AsyncApp
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_sdk.web.async_client import AsyncWebClient

from src.core.config import get_settings
from src.core.exceptions import AtlasError
from src.core.logging import get_logger
from src.core.models import (
    ConfidenceLevel,
    QueryFilters,
    QueryRequest,
    QueryResponse,
    SourceCitation,
    SourceType,
)
from src.context_assembly.assembler import ContextAssembler
from src.reasoning.engine import ReasoningEngine

logger = get_logger(__name__)

settings = get_settings()

# ── Slack App ────────────────────────────────────────────────────────────────

slack_app = AsyncApp(
    token=settings.slack_bot_token.get_secret_value() if settings.slack_bot_token else "",
    signing_secret=settings.slack_signing_secret.get_secret_value() if settings.slack_signing_secret else "",
)


# ── Response Formatting ─────────────────────────────────────────────────────


def format_confidence_emoji(confidence: ConfidenceLevel) -> str:
    """Map confidence to an emoji indicator."""
    return {
        ConfidenceLevel.HIGH: "🟢",
        ConfidenceLevel.MEDIUM: "🟡",
        ConfidenceLevel.LOW: "🔴",
    }.get(confidence, "⚪")


def format_citation_mrkdwn(citation: SourceCitation) -> str:
    """Format a single citation as Slack mrkdwn."""
    icon = {
        SourceType.GITHUB_PR: "📋",
        SourceType.GITHUB_ISSUE: "🐛",
        SourceType.JIRA_TICKET: "🎫",
        SourceType.SLACK_THREAD: "💬",
        SourceType.DOCUMENT: "📄",
        SourceType.CONFLUENCE_PAGE: "📄",
    }.get(citation.source_type, "📌")

    text = f"{icon} "
    if citation.source_url:
        text += f"<{citation.source_url}|{citation.source_id}>"
    else:
        text += f"`{citation.source_id}`"

    if citation.author:
        text += f" by {citation.author}"

    if citation.date:
        text += f" ({citation.date.strftime('%b %d, %Y')})"

    if citation.is_potentially_outdated:
        text += " ⚠️ _may be outdated_"

    return text


def build_slack_response(response: QueryResponse) -> list[dict[str, Any]]:
    """
    Build Slack Block Kit blocks from the query response.

    Layout:
      - Answer text (section)
      - Divider
      - Confidence badge
      - Citations (collapsed if many)
      - Footer with model/latency info
    """
    blocks: list[dict[str, Any]] = []

    # Main answer — Slack caps text blocks at 3000 chars
    answer = response.answer
    if len(answer) > 2900:
        answer = answer[:2900] + "\n\n_…response truncated. Ask in a thread for more detail._"

    blocks.append({
        "type": "section",
        "text": {"type": "mrkdwn", "text": answer},
    })

    blocks.append({"type": "divider"})

    # Confidence
    emoji = format_confidence_emoji(response.confidence)
    blocks.append({
        "type": "context",
        "elements": [
            {
                "type": "mrkdwn",
                "text": (
                    f"{emoji} *Confidence: {response.confidence.value}* — "
                    f"{response.confidence_reason}"
                ),
            }
        ],
    })

    # Citations
    if response.citations:
        citation_lines = [format_citation_mrkdwn(c) for c in response.citations[:8]]
        citation_text = "\n".join(citation_lines)

        if len(response.citations) > 8:
            citation_text += f"\n_…and {len(response.citations) - 8} more sources_"

        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*Sources:*\n{citation_text}"},
        })

    # Footer
    blocks.append({
        "type": "context",
        "elements": [
            {
                "type": "mrkdwn",
                "text": (
                    f"⚡ {response.latency_ms:.0f}ms · "
                    f"🤖 {response.model_used.split('/')[-1]} · "
                    f"📊 {response.tokens_used:,} tokens"
                ),
            }
        ],
    })

    return blocks


# ── Core Handler ─────────────────────────────────────────────────────────────


async def handle_atlas_query(
    query: str,
    user_id: str,
    channel_id: str,
    thread_ts: str | None,
    say,
    client: AsyncWebClient,
):
    """
    Core logic for handling an Atlas query from any Slack surface.
    Posts a "thinking" message, then replaces it with the answer.
    """
    if not query.strip():
        await say(
            text="Please ask me a question! Example: `/atlas why did we switch from REST to gRPC?`",
            thread_ts=thread_ts,
        )
        return

    # Post a "thinking" indicator
    thinking_msg = await client.chat_postMessage(
        channel=channel_id,
        text="🔍 Searching your engineering knowledge base…",
        thread_ts=thread_ts,
    )
    thinking_ts = thinking_msg["ts"]

    try:
        # Build query request
        # In production, we'd resolve permissions from the user's Slack identity
        request = QueryRequest(
            query=query,
            tenant_id="default",
            user_id=f"slack:{user_id}",
            permissions=[],
        )

        # Assemble context
        assembler = ContextAssembler(tenant_id="default")
        context = await assembler.assemble(request)

        # Generate answer
        engine = ReasoningEngine()
        response = await engine.answer(context)

        # Format and send
        blocks = build_slack_response(response)

        await client.chat_update(
            channel=channel_id,
            ts=thinking_ts,
            text=response.answer[:500],  # Fallback text for notifications
            blocks=blocks,
        )

        logger.info(
            "atlas.slack.query_answered",
            user_id=user_id,
            latency_ms=response.latency_ms,
            confidence=response.confidence.value,
        )

    except AtlasError as e:
        await client.chat_update(
            channel=channel_id,
            ts=thinking_ts,
            text=f"❌ Sorry, I hit an error: {e}",
        )
        logger.error("atlas.slack.query_error", error=str(e), user_id=user_id)

    except Exception as e:
        await client.chat_update(
            channel=channel_id,
            ts=thinking_ts,
            text="❌ Something went wrong. Please try again or contact the Atlas team.",
        )
        logger.exception("atlas.slack.unexpected_error", error=str(e), user_id=user_id)


# ── Slash Command ────────────────────────────────────────────────────────────


@slack_app.command("/atlas")
async def handle_slash_command(ack, command, say, client):
    """Handle /atlas <question> slash command."""
    await ack()  # Acknowledge within 3 seconds

    query = command.get("text", "").strip()
    user_id = command["user_id"]
    channel_id = command["channel_id"]

    await handle_atlas_query(
        query=query,
        user_id=user_id,
        channel_id=channel_id,
        thread_ts=None,
        say=say,
        client=client,
    )


# ── App Mention ──────────────────────────────────────────────────────────────


@slack_app.event("app_mention")
async def handle_mention(event, say, client):
    """Handle @Atlas mentions in channels."""
    import re

    text = event.get("text", "")
    # Remove the @mention to get the query
    query = re.sub(r"<@[A-Z0-9]+>", "", text).strip()

    await handle_atlas_query(
        query=query,
        user_id=event["user"],
        channel_id=event["channel"],
        thread_ts=event.get("thread_ts") or event["ts"],
        say=say,
        client=client,
    )


# ── Direct Message ───────────────────────────────────────────────────────────


@slack_app.event("message")
async def handle_dm(event, say, client):
    """Handle direct messages to Atlas."""
    # Only respond to DMs (channel type 'im'), ignore bot messages
    if event.get("channel_type") != "im":
        return
    if event.get("bot_id"):
        return

    query = event.get("text", "").strip()

    await handle_atlas_query(
        query=query,
        user_id=event["user"],
        channel_id=event["channel"],
        thread_ts=event.get("thread_ts") or event["ts"],
        say=say,
        client=client,
    )


# ── Runner ───────────────────────────────────────────────────────────────────


async def start_slack_bot():
    """Start the Slack bot in Socket Mode."""
    if not settings.slack_app_token:
        logger.warning("atlas.slack.no_app_token", msg="Slack bot disabled — no ATLAS_SLACK_APP_TOKEN set")
        return

    handler = AsyncSocketModeHandler(
        slack_app,
        settings.slack_app_token.get_secret_value(),
    )
    logger.info("atlas.slack.starting")
    await handler.start_async()
