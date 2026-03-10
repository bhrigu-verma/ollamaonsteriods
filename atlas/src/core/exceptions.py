"""
Custom exceptions for Atlas.

Structured exception hierarchy so we can handle errors consistently
across all layers and return appropriate HTTP status codes.
"""

from __future__ import annotations


class AtlasError(Exception):
    """Base exception for all Atlas errors."""

    def __init__(self, message: str, detail: str = "", status_code: int = 500):
        self.message = message
        self.detail = detail
        self.status_code = status_code
        super().__init__(message)


# ── Ingestion Errors ─────────────────────────────────────────────────────────


class IngestionError(AtlasError):
    """Error during data ingestion from a source."""

    def __init__(self, source: str, message: str, detail: str = ""):
        super().__init__(
            message=f"Ingestion error from {source}: {message}",
            detail=detail,
            status_code=502,
        )
        self.source = source


class RateLimitError(IngestionError):
    """Rate limited by an external API."""

    def __init__(self, source: str, retry_after: int = 60):
        super().__init__(
            source=source,
            message=f"Rate limited. Retry after {retry_after}s",
        )
        self.retry_after = retry_after


class WebhookVerificationError(AtlasError):
    """Webhook signature verification failed."""

    def __init__(self, source: str):
        super().__init__(
            message=f"Webhook signature verification failed for {source}",
            status_code=401,
        )


# ── Processing Errors ────────────────────────────────────────────────────────


class ChunkingError(AtlasError):
    """Error during content chunking."""

    def __init__(self, message: str, document_id: str = ""):
        super().__init__(message=message, detail=f"document_id={document_id}")


class EmbeddingError(AtlasError):
    """Error generating embeddings."""

    def __init__(self, message: str, provider: str = ""):
        super().__init__(message=message, detail=f"provider={provider}")


class EntityLinkingError(AtlasError):
    """Error linking entities across sources."""

    def __init__(self, message: str):
        super().__init__(message=message)


# ── Context Assembly Errors ──────────────────────────────────────────────────


class ContextAssemblyError(AtlasError):
    """Error assembling context for a query."""

    def __init__(self, message: str, query: str = ""):
        super().__init__(message=message, detail=f"query={query[:100]}")


class TokenBudgetExceeded(ContextAssemblyError):
    """Context exceeds the token budget."""

    def __init__(self, actual: int, budget: int):
        super().__init__(
            message=f"Token budget exceeded: {actual} > {budget}",
        )
        self.actual = actual
        self.budget = budget


# ── Reasoning Errors ─────────────────────────────────────────────────────────


class LLMError(AtlasError):
    """Error from the LLM provider."""

    def __init__(self, message: str, model: str = "", provider: str = "anthropic"):
        super().__init__(
            message=f"LLM error ({provider}/{model}): {message}",
            status_code=502,
        )
        self.model = model
        self.provider = provider


class LLMRateLimitError(LLMError):
    """Rate limited by the LLM provider."""

    def __init__(self, model: str, retry_after: int = 60):
        super().__init__(
            message=f"Rate limited. Retry after {retry_after}s",
            model=model,
        )
        self.retry_after = retry_after


# ── Security Errors ──────────────────────────────────────────────────────────


class AuthenticationError(AtlasError):
    """User is not authenticated."""

    def __init__(self, message: str = "Authentication required"):
        super().__init__(message=message, status_code=401)


class AuthorizationError(AtlasError):
    """User does not have permission."""

    def __init__(self, message: str = "Insufficient permissions", resource: str = ""):
        super().__init__(
            message=message,
            detail=f"resource={resource}",
            status_code=403,
        )
        self.resource = resource


class TenantIsolationError(AtlasError):
    """Attempted cross-tenant data access."""

    def __init__(self):
        super().__init__(
            message="Cross-tenant data access denied",
            status_code=403,
        )


# ── Validation Errors ────────────────────────────────────────────────────────


class ValidationError(AtlasError):
    """Input validation error."""

    def __init__(self, message: str, field: str = ""):
        super().__init__(
            message=message,
            detail=f"field={field}" if field else "",
            status_code=422,
        )


class NotFoundError(AtlasError):
    """Resource not found."""

    def __init__(self, resource_type: str, resource_id: str):
        super().__init__(
            message=f"{resource_type} not found: {resource_id}",
            status_code=404,
        )
        self.resource_type = resource_type
        self.resource_id = resource_id
