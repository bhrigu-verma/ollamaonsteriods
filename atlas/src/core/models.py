"""
Atlas Domain Models.

All shared data structures used across the system.
These are Pydantic models (not ORM models) — used for validation, serialization,
and as the common language between layers.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


# ── Enums ────────────────────────────────────────────────────────────────────


class SourceType(str, Enum):
    """Type of data source."""

    GITHUB_PR = "github_pr"
    GITHUB_COMMIT = "github_commit"
    GITHUB_ISSUE = "github_issue"
    GITHUB_FILE = "github_file"
    GITHUB_REPO = "github_repo"
    JIRA_TICKET = "jira_ticket"
    JIRA_EPIC = "jira_epic"
    SLACK_THREAD = "slack_thread"
    SLACK_MESSAGE = "slack_message"
    CONFLUENCE_PAGE = "confluence_page"
    NOTION_PAGE = "notion_page"
    DOCUMENT = "document"


class ChunkType(str, Enum):
    """Semantic type of a chunk."""

    CODE_FUNCTION = "code_function"
    CODE_CLASS = "code_class"
    CODE_MODULE = "code_module"
    PR_DESCRIPTION = "pr_description"
    PR_REVIEW_THREAD = "pr_review_thread"
    PR_COMMENT = "pr_comment"
    COMMIT_MESSAGE = "commit_message"
    TICKET_FULL = "ticket_full"
    SLACK_THREAD = "slack_thread"
    DOC_SECTION = "doc_section"
    DOC_FULL = "doc_full"


class QuestionType(str, Enum):
    """Classification of a user's question."""

    WHY = "why"  # Needs decisions + history
    HOW = "how"  # Needs code + docs + examples
    WHO = "who"  # Needs graph traversal (expertise)
    WHAT_BROKE = "what_broke"  # Needs incidents + PRs
    WHERE = "where"  # Code navigation
    WHAT_IS = "what_is"  # Conceptual explanation
    COMPARE = "compare"  # Compare approaches/options
    STATUS = "status"  # Current state of something
    GENERAL = "general"  # Catch-all


class ConfidenceLevel(str, Enum):
    """Confidence in the answer quality."""

    HIGH = "high"  # Multiple corroborating recent sources
    MEDIUM = "medium"  # Single source or older data
    LOW = "low"  # No good sources, model is inferring
    UNKNOWN = "unknown"


class IngestionStatus(str, Enum):
    """Status of a data source ingestion."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    PARTIAL = "partial"


# ── Entity References ────────────────────────────────────────────────────────


class EntityRef(BaseModel):
    """A reference to another entity in the system."""

    entity_type: str  # "pr", "ticket", "slack_thread", "service", "person"
    entity_id: str  # "PR-1847", "ENG-402", "C04X...", etc.
    source: str | None = None  # Where this reference was found
    confidence: float = 1.0  # How confident we are in the link (0-1)


class Permission(BaseModel):
    """Permission entry for a piece of content."""

    source_type: SourceType
    resource_id: str  # "org/repo-name", "PROJECT-KEY", "C04X...", "*" for all
    level: str = "read"  # "read", "write", "admin"


# ── Core Domain Models ───────────────────────────────────────────────────────


class StalenessScore(BaseModel):
    """How stale/outdated a piece of content is."""

    score: float = Field(ge=0.0, le=1.0, description="0.0 = fresh, 1.0 = very stale")
    reason: str = ""
    last_checked: datetime = Field(default_factory=datetime.utcnow)
    superseded_by: list[str] = Field(default_factory=list)  # IDs of newer content
    file_churn_rate: float = 0.0  # Changes per month to referenced files


class ChunkMetadata(BaseModel):
    """Rich metadata attached to every chunk."""

    source_type: SourceType
    source_id: str
    source_url: str = ""
    author: str = ""
    timestamp: datetime
    age_days: int = 0
    repo: str | None = None
    service: str | None = None
    tags: list[str] = Field(default_factory=list)
    staleness: StalenessScore = Field(default_factory=StalenessScore)
    linked_entities: list[EntityRef] = Field(default_factory=list)
    permissions: list[Permission] = Field(default_factory=list)
    language: str | None = None  # For code chunks


class SourceDocument(BaseModel):
    """A normalized document from any source — the universal input format."""

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    tenant_id: str
    source_type: SourceType
    source_id: str  # Original ID from the source system
    source_url: str = ""
    title: str
    content: str
    author: str = ""
    created_at: datetime
    updated_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    permissions: list[Permission] = Field(default_factory=list)
    linked_entities: list[EntityRef] = Field(default_factory=list)
    raw_data: dict[str, Any] | None = None  # Original API response, for debugging


class Chunk(BaseModel):
    """A semantically meaningful piece of content, ready for embedding."""

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    document_id: str  # FK to SourceDocument
    tenant_id: str
    content: str
    chunk_type: ChunkType
    metadata: ChunkMetadata
    embedding: list[float] | None = None  # Set after embedding
    token_count: int = 0


# ── Query & Response Models ──────────────────────────────────────────────────


class QueryRequest(BaseModel):
    """Incoming query from any interface."""

    query: str
    user_id: str
    tenant_id: str
    permissions: list[Permission] = Field(default_factory=list)
    conversation_id: str | None = None  # For multi-turn
    filters: QueryFilters | None = None


class QueryFilters(BaseModel):
    """Optional filters to narrow search."""

    repos: list[str] | None = None
    services: list[str] | None = None
    source_types: list[SourceType] | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    authors: list[str] | None = None


class RetrievalPlan(BaseModel):
    """Plan for how to retrieve context for a query."""

    question_type: QuestionType
    search_strategies: list[SearchStrategy]
    estimated_sources: int = 0


class SearchStrategy(BaseModel):
    """A single search step in a retrieval plan."""

    strategy_type: str  # "vector", "graph", "keyword", "entity_lookup"
    description: str
    params: dict[str, Any] = Field(default_factory=dict)
    priority: int = 0  # Higher = more important


class RetrievedContext(BaseModel):
    """A piece of context retrieved for answering a query."""

    chunk: Chunk
    relevance_score: float = 0.0
    retrieval_method: str = ""  # "vector", "graph", "keyword"
    expanded_content: str | None = None  # Full document if expanded


class AssembledContext(BaseModel):
    """The final assembled context ready for the LLM."""

    query: QueryRequest
    question_type: QuestionType
    contexts: list[RetrievedContext]
    total_tokens: int = 0
    retrieval_plan: RetrievalPlan | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class SourceCitation(BaseModel):
    """A citation to a source document in a response."""

    source_type: SourceType
    source_id: str
    source_url: str = ""
    title: str = ""
    author: str = ""
    date: datetime | None = None
    relevance: str = ""  # Why this source is relevant
    is_potentially_outdated: bool = False
    staleness_reason: str = ""


class QueryResponse(BaseModel):
    """Response to a query."""

    query_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    answer: str
    confidence: ConfidenceLevel = ConfidenceLevel.UNKNOWN
    confidence_reason: str = ""
    citations: list[SourceCitation] = Field(default_factory=list)
    model_used: str = ""
    tokens_used: int = 0
    latency_ms: float = 0.0
    cached: bool = False


# ── Knowledge Graph Models ───────────────────────────────────────────────────


class GraphNode(BaseModel):
    """A node in the knowledge graph."""

    id: str
    node_type: str  # "Person", "Repository", "Service", "PR", "Ticket", etc.
    properties: dict[str, Any] = Field(default_factory=dict)
    tenant_id: str = ""


class GraphEdge(BaseModel):
    """An edge in the knowledge graph."""

    source_id: str
    target_id: str
    edge_type: str  # "authored", "reviewed", "closes", "modifies", etc.
    properties: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime | None = None


# ── Tenant & User Models ────────────────────────────────────────────────────


class Tenant(BaseModel):
    """An organization using Atlas."""

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    slug: str
    created_at: datetime = Field(default_factory=datetime.utcnow)
    settings: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True


class User(BaseModel):
    """A user within a tenant."""

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    tenant_id: str
    email: str
    name: str
    role: str = "member"  # "admin", "member"
    github_username: str | None = None
    jira_username: str | None = None
    slack_user_id: str | None = None
    is_active: bool = True
    created_at: datetime = Field(default_factory=datetime.utcnow)


# ── Audit Log ────────────────────────────────────────────────────────────────


class AuditLogEntry(BaseModel):
    """Immutable audit log entry — every query is recorded."""

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    tenant_id: str
    user_id: str
    action: str  # "query", "ingest", "admin_action"
    query: str = ""
    question_type: str = ""
    confidence: str = ""
    model_used: str = ""
    tokens_used: int = 0
    latency_ms: float = 0.0
    sources_accessed: int = 0
    source_ids: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


# ── Events ───────────────────────────────────────────────────────────────────


class IngestionEvent(BaseModel):
    """Event published to the queue when new data arrives."""

    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    event_type: str  # "document_created", "document_updated", "document_deleted"
    tenant_id: str
    source_type: SourceType
    source_id: str
    document: SourceDocument | None = None
    timestamp: datetime = Field(default_factory=datetime.utcnow)
