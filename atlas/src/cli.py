"""
Atlas CLI — Command-line interface for administration and bulk operations.

Usage:
  atlas ingest github              — Bulk ingest from GitHub
  atlas ingest jira                — Bulk ingest from Jira
  atlas ingest slack               — Bulk ingest from Slack
  atlas ask "your question"        — Ask Atlas from the terminal
  atlas serve                      — Start the API server
  atlas serve --with-slack         — Start API + Slack bot
  atlas health                     — Check infrastructure health
"""

from __future__ import annotations

import asyncio
import sys

import click

from src.core.config import get_settings
from src.core.logging import get_logger

logger = get_logger(__name__)


@click.group()
@click.version_option(version="0.1.0", prog_name="atlas")
def cli():
    """Atlas — Internal developer copilot."""
    pass


# ── Serve ────────────────────────────────────────────────────────────────────


@cli.command()
@click.option("--host", default="0.0.0.0", help="Host to bind to")
@click.option("--port", default=8000, help="Port to bind to")
@click.option("--workers", default=1, help="Number of workers")
@click.option("--reload", is_flag=True, help="Auto-reload on code changes")
@click.option("--with-slack", is_flag=True, help="Also start the Slack bot")
def serve(host: str, port: int, workers: int, reload: bool, with_slack: bool):
    """Start the Atlas API server."""
    import uvicorn

    if with_slack:
        click.echo("🤖 Starting Atlas API + Slack bot...")
        # Run Slack bot in background thread
        import threading

        def run_slack():
            from src.interfaces.slack_bot.app import start_slack_bot
            asyncio.run(start_slack_bot())

        slack_thread = threading.Thread(target=run_slack, daemon=True)
        slack_thread.start()
    else:
        click.echo("🚀 Starting Atlas API...")

    uvicorn.run(
        "src.interfaces.api.main:app",
        host=host,
        port=port,
        workers=workers,
        reload=reload,
        log_level="info",
    )


# ── Ingest ───────────────────────────────────────────────────────────────────


@cli.group()
def ingest():
    """Bulk ingest data from external sources."""
    pass


@ingest.command("github")
@click.option("--tenant", default="default", help="Tenant ID")
@click.option("--repos", default=None, help="Comma-separated repo names (default: all)")
def ingest_github(tenant: str, repos: str | None):
    """Bulk ingest pull requests, issues, and docs from GitHub."""

    async def run():
        from src.core.database import init_redis, init_qdrant, init_neo4j, close_all_connections
        from src.ingestion.github.ingester import GitHubIngester
        from src.processing.pipeline import ProcessingPipeline

        await init_redis()
        await init_qdrant()
        await init_neo4j()

        try:
            ingester = GitHubIngester(tenant_id=tenant)
            pipeline = ProcessingPipeline(tenant_id=tenant)

            repo_list = repos.split(",") if repos else None
            click.echo(f"📡 Ingesting from GitHub (org: {get_settings().github_org})...")

            documents = await ingester.bulk_ingest(repos=repo_list)
            click.echo(f"📥 Fetched {len(documents)} documents")

            click.echo("⚙️  Processing documents...")
            await pipeline.process_batch(documents)
            click.echo(f"✅ Processed {len(documents)} documents into the knowledge base")

        finally:
            await close_all_connections()

    asyncio.run(run())


@ingest.command("jira")
@click.option("--tenant", default="default", help="Tenant ID")
@click.option("--jql", default=None, help="Custom JQL filter")
@click.option("--days", default=90, help="Ingest tickets updated in the last N days")
def ingest_jira(tenant: str, jql: str | None, days: int):
    """Bulk ingest tickets and epics from Jira."""

    async def run():
        from src.core.database import init_redis, init_qdrant, init_neo4j, close_all_connections
        from src.ingestion.jira.ingester import JiraIngester
        from src.processing.pipeline import ProcessingPipeline

        await init_redis()
        await init_qdrant()
        await init_neo4j()

        try:
            ingester = JiraIngester(tenant_id=tenant)
            pipeline = ProcessingPipeline(tenant_id=tenant)

            if not jql:
                jql_query = f"updated >= -{days}d ORDER BY updated DESC"
            else:
                jql_query = jql

            click.echo(f"📡 Ingesting from Jira (JQL: {jql_query[:80]})...")
            documents = await ingester.bulk_ingest(jql=jql_query)
            click.echo(f"📥 Fetched {len(documents)} documents")

            click.echo("⚙️  Processing documents...")
            await pipeline.process_batch(documents)
            click.echo(f"✅ Processed {len(documents)} documents into the knowledge base")

        finally:
            await close_all_connections()

    asyncio.run(run())


@ingest.command("slack")
@click.option("--tenant", default="default", help="Tenant ID")
@click.option("--channels", default=None, help="Comma-separated channel IDs")
@click.option("--days", default=90, help="Ingest messages from the last N days")
def ingest_slack(tenant: str, channels: str | None, days: int):
    """Bulk ingest threads and decisions from Slack."""

    async def run():
        from src.core.database import init_redis, init_qdrant, init_neo4j, close_all_connections
        from src.ingestion.slack.ingester import SlackIngester
        from src.processing.pipeline import ProcessingPipeline

        await init_redis()
        await init_qdrant()
        await init_neo4j()

        try:
            ingester = SlackIngester(tenant_id=tenant)
            pipeline = ProcessingPipeline(tenant_id=tenant)

            channel_list = channels.split(",") if channels else None
            click.echo(f"📡 Ingesting from Slack (last {days} days)...")

            documents = await ingester.bulk_ingest(
                channel_ids=channel_list,
                days_back=days,
            )
            click.echo(f"📥 Fetched {len(documents)} documents")

            click.echo("⚙️  Processing documents...")
            await pipeline.process_batch(documents)
            click.echo(f"✅ Processed {len(documents)} documents into the knowledge base")

        finally:
            await close_all_connections()

    asyncio.run(run())


# ── Ask ──────────────────────────────────────────────────────────────────────


@cli.command()
@click.argument("question")
@click.option("--tenant", default="default", help="Tenant ID")
def ask(question: str, tenant: str):
    """Ask Atlas a question from the terminal."""

    async def run():
        from src.core.database import init_redis, init_qdrant, init_neo4j, close_all_connections
        from src.core.models import QueryRequest
        from src.context_assembly.assembler import ContextAssembler
        from src.reasoning.engine import ReasoningEngine

        await init_redis()
        await init_qdrant()
        await init_neo4j()

        try:
            request = QueryRequest(
                query=question,
                tenant_id=tenant,
                user_id="cli-user",
                permissions=[],
            )

            click.echo("🔍 Searching knowledge base...\n")

            assembler = ContextAssembler(tenant_id=tenant)
            context = await assembler.assemble(request)

            engine = ReasoningEngine()
            response = await engine.answer(context)

            # Print answer
            click.echo(response.answer)

            # Print metadata
            click.echo(f"\n{'─' * 60}")
            click.echo(
                f"Confidence: {response.confidence.value} — {response.confidence_reason}"
            )
            click.echo(f"Model: {response.model_used} | Tokens: {response.tokens_used:,}")
            click.echo(f"Latency: {response.latency_ms:.0f}ms")

            if response.citations:
                click.echo(f"\nSources ({len(response.citations)}):")
                for c in response.citations[:5]:
                    outdated = " ⚠️ may be outdated" if c.is_potentially_outdated else ""
                    click.echo(f"  • {c.source_id}{outdated}")

        finally:
            await close_all_connections()

    asyncio.run(run())


# ── Health ───────────────────────────────────────────────────────────────────


@cli.command()
def health():
    """Check infrastructure health."""

    async def run():
        click.echo("🏥 Checking Atlas infrastructure...\n")
        results: dict[str, str] = {}

        # Redis
        try:
            from src.core.database import init_redis, get_redis
            await init_redis()
            redis = await get_redis()
            await redis.ping()
            results["Redis"] = "✅ Connected"
        except Exception as e:
            results["Redis"] = f"❌ {e}"

        # Qdrant
        try:
            from src.core.database import init_qdrant, get_qdrant
            await init_qdrant()
            qdrant = await get_qdrant()
            collections = await qdrant.get_collections()
            results["Qdrant"] = f"✅ Connected ({len(collections.collections)} collections)"
        except Exception as e:
            results["Qdrant"] = f"❌ {e}"

        # Neo4j
        try:
            from src.core.database import init_neo4j, get_neo4j
            await init_neo4j()
            driver = await get_neo4j()
            await driver.verify_connectivity()
            results["Neo4j"] = "✅ Connected"
        except Exception as e:
            results["Neo4j"] = f"❌ {e}"

        for service, status in results.items():
            click.echo(f"  {service}: {status}")

        from src.core.database import close_all_connections
        await close_all_connections()

    asyncio.run(run())


# ── Entrypoint ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    cli()
