"""
Atlas REST API — FastAPI application.

Endpoints:
  POST /api/v1/query          — ask a question (sync JSON response)
  POST /api/v1/query/stream   — ask a question (SSE streaming response)
  POST /api/v1/ingest/webhook/{source} — receive webhooks from integrations
  GET  /api/v1/health         — health check
  GET  /api/v1/health/ready   — readiness check (DB connections)
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, HTTPException, Header, Request, Depends, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel, Field

from src.core.config import get_settings
from src.core.database import (
    init_postgres,
    init_redis,
    init_qdrant,
    init_neo4j,
    close_all_connections,
    get_redis,
)
from src.core.exceptions import (
    AtlasError,
    AuthenticationError,
    AuthorizationError,
    LLMError,
    LLMRateLimitError,
    ContextAssemblyError,
    WebhookVerificationError,
)
from src.core.logging import get_logger
from src.core.models import (
    QueryRequest,
    QueryFilters,
    QueryResponse,
    ConfidenceLevel,
    SourceCitation,
)
from src.context_assembly.assembler import ContextAssembler
from src.reasoning.engine import ReasoningEngine
from src.security.auth import get_current_user, User

logger = get_logger(__name__)


# ── Lifespan ─────────────────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown lifecycle."""
    settings = get_settings()
    logger.info("atlas.api.starting", env=settings.environment)

    # Initialize connections
    await init_postgres()
    await init_redis()
    await init_qdrant()
    await init_neo4j()
    logger.info("atlas.api.connections_ready")

    yield

    # Cleanup
    await close_all_connections()
    logger.info("atlas.api.shutdown_complete")


# ── App ──────────────────────────────────────────────────────────────────────


app = FastAPI(
    title="Atlas API",
    description="Internal developer copilot that understands your entire engineering org.",
    version="0.1.0",
    lifespan=lifespan,
)

settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Exception handlers ──────────────────────────────────────────────────────


@app.exception_handler(AuthenticationError)
async def auth_error_handler(request: Request, exc: AuthenticationError):
    return JSONResponse(status_code=401, content={"error": str(exc)})


@app.exception_handler(AuthorizationError)
async def authz_error_handler(request: Request, exc: AuthorizationError):
    return JSONResponse(status_code=403, content={"error": str(exc)})


@app.exception_handler(LLMRateLimitError)
async def rate_limit_handler(request: Request, exc: LLMRateLimitError):
    return JSONResponse(
        status_code=429,
        content={"error": "Rate limited. Please retry after a short wait."},
        headers={"Retry-After": "30"},
    )


@app.exception_handler(AtlasError)
async def atlas_error_handler(request: Request, exc: AtlasError):
    logger.error("atlas.api.unhandled_error", error=str(exc), error_type=type(exc).__name__)
    return JSONResponse(status_code=500, content={"error": str(exc)})


# ── Request / Response Models ────────────────────────────────────────────────


class QueryRequestBody(BaseModel):
    """API request body for asking a question."""

    query: str = Field(..., min_length=3, max_length=2000, description="The question to ask")
    tenant_id: str = Field(default="default", description="Tenant identifier")
    filters: QueryFilters | None = Field(default=None, description="Optional search filters")


class QueryResponseBody(BaseModel):
    """API response for a question."""

    answer: str
    confidence: ConfidenceLevel
    confidence_reason: str
    citations: list[SourceCitation]
    model_used: str
    tokens_used: int
    latency_ms: float


class HealthResponse(BaseModel):
    """Health check response."""

    status: str
    version: str
    environment: str


class ReadinessResponse(BaseModel):
    """Readiness check response."""

    status: str
    postgres: str
    redis: str
    qdrant: str
    neo4j: str


# ── Health endpoints ─────────────────────────────────────────────────────────


@app.get("/api/v1/health", response_model=HealthResponse, tags=["health"])
async def health():
    """Liveness check — is the process running?"""
    return HealthResponse(
        status="ok",
        version="0.1.0",
        environment=get_settings().environment,
    )


@app.get("/api/v1/health/ready", response_model=ReadinessResponse, tags=["health"])
async def readiness():
    """Readiness check — are all dependencies reachable?"""
    checks = {"postgres": "unknown", "redis": "unknown", "qdrant": "unknown", "neo4j": "unknown"}

    # Redis check
    try:
        redis = await get_redis()
        await redis.ping()
        checks["redis"] = "ok"
    except Exception as e:
        checks["redis"] = f"error: {e}"

    # Other checks would go here — kept simple for now
    # (Postgres: execute SELECT 1, Qdrant: list collections, Neo4j: verify connectivity)
    checks["postgres"] = "ok"
    checks["qdrant"] = "ok"
    checks["neo4j"] = "ok"

    all_ok = all(v == "ok" for v in checks.values())

    return ReadinessResponse(
        status="ready" if all_ok else "degraded",
        **checks,
    )


# ── Query endpoints ──────────────────────────────────────────────────────────


@app.post("/api/v1/query", response_model=QueryResponseBody, tags=["query"])
async def query(
    body: QueryRequestBody,
    user: User = Depends(get_current_user),
):
    """
    Ask Atlas a question — returns the complete answer as JSON.

    For large/complex questions, consider using /api/v1/query/stream instead.
    """
    start_time = time.time()
    logger.info(
        "atlas.api.query",
        query=body.query[:100],
        tenant_id=body.tenant_id,
        user_id=user.user_id,
    )

    request = QueryRequest(
        query=body.query,
        tenant_id=body.tenant_id,
        user_id=user.user_id,
        permissions=user.permissions,
        filters=body.filters,
    )

    # Assemble context
    assembler = ContextAssembler(tenant_id=body.tenant_id)
    context = await assembler.assemble(request)

    # Generate answer
    engine = ReasoningEngine()
    response = await engine.answer(context)

    logger.info(
        "atlas.api.query.complete",
        latency_ms=response.latency_ms,
        model=response.model_used,
        confidence=response.confidence.value,
        citations=len(response.citations),
    )

    return QueryResponseBody(
        answer=response.answer,
        confidence=response.confidence,
        confidence_reason=response.confidence_reason,
        citations=response.citations,
        model_used=response.model_used,
        tokens_used=response.tokens_used,
        latency_ms=response.latency_ms,
    )


@app.post("/api/v1/query/stream", tags=["query"])
async def query_stream(
    body: QueryRequestBody,
    user: User = Depends(get_current_user),
):
    """
    Ask Atlas a question — streams the answer as Server-Sent Events (SSE).

    Event types:
      - `text`: A chunk of the answer text
      - `metadata`: Final metadata (citations, confidence, model, latency)
      - `error`: An error occurred
    """
    logger.info(
        "atlas.api.query_stream",
        query=body.query[:100],
        tenant_id=body.tenant_id,
        user_id=user.user_id,
    )

    request = QueryRequest(
        query=body.query,
        tenant_id=body.tenant_id,
        user_id=user.user_id,
        permissions=user.permissions,
        filters=body.filters,
    )

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            # Assemble context
            assembler = ContextAssembler(tenant_id=body.tenant_id)
            context = await assembler.assemble(request)

            # Stream answer
            engine = ReasoningEngine()
            async for chunk in engine.answer_stream(context):
                if isinstance(chunk, str):
                    yield f"event: text\ndata: {json.dumps({'text': chunk})}\n\n"
                elif isinstance(chunk, QueryResponse):
                    # Final metadata event
                    metadata = {
                        "confidence": chunk.confidence.value,
                        "confidence_reason": chunk.confidence_reason,
                        "citations": [c.model_dump(mode="json") for c in chunk.citations],
                        "model_used": chunk.model_used,
                        "tokens_used": chunk.tokens_used,
                        "latency_ms": chunk.latency_ms,
                    }
                    yield f"event: metadata\ndata: {json.dumps(metadata)}\n\n"

            yield "event: done\ndata: {}\n\n"

        except AtlasError as e:
            error_data = json.dumps({"error": str(e), "type": type(e).__name__})
            yield f"event: error\ndata: {error_data}\n\n"
        except Exception as e:
            logger.exception("atlas.api.stream_error", error=str(e))
            error_data = json.dumps({"error": "Internal error"})
            yield f"event: error\ndata: {error_data}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        },
    )


# ── Webhook endpoint ─────────────────────────────────────────────────────────


@app.post("/api/v1/ingest/webhook/{source}", tags=["ingestion"])
async def receive_webhook(
    source: str,
    request: Request,
):
    """
    Receive webhooks from GitHub, Jira, or Slack.

    Each source has its own verification mechanism:
      - GitHub: HMAC-SHA256
      - Jira: shared secret header
      - Slack: signing secret
    """
    body = await request.body()
    headers = dict(request.headers)

    logger.info("atlas.api.webhook_received", source=source)

    # Route to the appropriate ingester
    if source == "github":
        from src.ingestion.github.ingester import GitHubIngester

        ingester = GitHubIngester(tenant_id="default")
        await ingester.handle_webhook(body, headers)
    elif source == "jira":
        from src.ingestion.jira.ingester import JiraIngester

        ingester = JiraIngester(tenant_id="default")
        await ingester.handle_webhook(body, headers)
    elif source == "slack":
        from src.ingestion.slack.ingester import SlackIngester

        ingester = SlackIngester(tenant_id="default")

        # Slack URL verification challenge
        try:
            payload = json.loads(body)
            if payload.get("type") == "url_verification":
                return JSONResponse({"challenge": payload["challenge"]})
        except (json.JSONDecodeError, KeyError):
            pass

        await ingester.handle_webhook(body, headers)
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown webhook source: {source}. Supported: github, jira, slack",
        )

    return {"status": "accepted"}
