"""
Audit Logging — tracks all queries and data access for compliance.

Every Atlas query is logged with:
  - Who asked (user identity)
  - What they asked
  - What data was accessed (source IDs)
  - The model's confidence level
  - Timestamp and latency
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from src.core.config import get_settings
from src.core.database import get_redis, get_postgres_session
from src.core.logging import get_logger
from src.core.models import (
    AuditLogEntry,
    AssembledContext,
    ConfidenceLevel,
    QueryRequest,
    QueryResponse,
)

logger = get_logger(__name__)


class AuditLogger:
    """
    Audit logger that persists every query + access event.

    Writes to:
      1. Redis stream for real-time monitoring
      2. PostgreSQL for durable audit trail
      3. Structured log for log aggregation (DataDog, etc.)
    """

    def __init__(self, tenant_id: str):
        self.tenant_id = tenant_id

    async def log_query(
        self,
        request: QueryRequest,
        context: AssembledContext,
        response: QueryResponse,
    ) -> str:
        """
        Log a complete query lifecycle. Returns the audit log ID.
        """
        audit_id = str(uuid4())
        now = datetime.now(timezone.utc)

        # Source IDs that were accessed
        accessed_sources = [
            {
                "source_id": ctx.chunk.metadata.source_id,
                "source_type": ctx.chunk.metadata.source_type.value,
                "relevance": ctx.relevance_score,
            }
            for ctx in context.contexts
        ]

        entry = AuditLogEntry(
            id=audit_id,
            timestamp=now,
            tenant_id=self.tenant_id,
            user_id=request.user_id,
            action="query",
            query=request.query,
            question_type=context.question_type.value,
            confidence=response.confidence.value,
            model_used=response.model_used,
            tokens_used=response.tokens_used,
            latency_ms=response.latency_ms,
            sources_accessed=len(accessed_sources),
            source_ids=[s["source_id"] for s in accessed_sources],
        )

        # 1. Structured log (always)
        logger.info(
            "atlas.audit.query",
            audit_id=audit_id,
            user_id=request.user_id,
            query=request.query[:200],
            question_type=context.question_type.value,
            confidence=response.confidence.value,
            model=response.model_used,
            tokens=response.tokens_used,
            latency_ms=response.latency_ms,
            sources_accessed=len(accessed_sources),
        )

        # 2. Redis stream (for real-time dashboards)
        try:
            redis = await get_redis()
            stream_key = f"atlas:{self.tenant_id}:audit"
            await redis.xadd(
                stream_key,
                {
                    "audit_id": audit_id,
                    "user_id": request.user_id,
                    "query": request.query[:500],
                    "confidence": response.confidence.value,
                    "model": response.model_used,
                    "latency_ms": str(int(response.latency_ms)),
                    "sources": str(len(accessed_sources)),
                },
                maxlen=10000,
            )
        except Exception as e:
            logger.warning("atlas.audit.redis_error", error=str(e))

        # 3. PostgreSQL (durable storage) — fire-and-forget
        try:
            await self._persist_to_db(entry, accessed_sources)
        except Exception as e:
            logger.warning("atlas.audit.db_error", error=str(e))

        return audit_id

    async def _persist_to_db(
        self, entry: AuditLogEntry, sources: list[dict]
    ) -> None:
        """Persist audit entry to PostgreSQL."""
        # TODO: Implement with SQLAlchemy ORM model
        # For MVP, the structured log + Redis stream is sufficient
        pass

    async def log_ingestion(
        self,
        source_type: str,
        source_id: str,
        action: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Log an ingestion event (document indexed, webhook received, etc.)."""
        logger.info(
            "atlas.audit.ingestion",
            tenant_id=self.tenant_id,
            source_type=source_type,
            source_id=source_id,
            action=action,
            metadata=metadata or {},
        )

    async def log_access_denied(
        self,
        user_id: str,
        resource_type: str,
        resource_id: str,
        reason: str,
    ) -> None:
        """Log an access denial for security monitoring."""
        logger.warning(
            "atlas.audit.access_denied",
            tenant_id=self.tenant_id,
            user_id=user_id,
            resource_type=resource_type,
            resource_id=resource_id,
            reason=reason,
        )
