"""
Semantic Chunking Engine.

Don't chunk naively by character count. Chunk by semantic unit:
  - Code files → by function / class (using tree-sitter or regex fallback)
  - PRs → title+description as one chunk; each review thread separate
  - Slack → full thread as one chunk (never split threads)
  - Docs → by section (H2/H3 headers)
  - Tickets → keep whole ticket as one chunk

Each chunk gets rich metadata from the parent SourceDocument.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from src.core.logging import get_logger
from src.core.models import (
    Chunk,
    ChunkMetadata,
    ChunkType,
    StalenessScore,
    SourceDocument,
    SourceType,
)

logger = get_logger(__name__)

# Max chunk size in characters — if a chunk exceeds this, it gets split
MAX_CHUNK_CHARS = 8000
# Min chunk size — chunks smaller than this get merged with neighbors
MIN_CHUNK_CHARS = 100


class SemanticChunker:
    """Chunks SourceDocuments into semantically meaningful pieces."""

    def chunk(self, document: SourceDocument) -> list[Chunk]:
        """
        Chunk a SourceDocument based on its type.
        Returns a list of Chunks with metadata.
        """
        strategy = self._get_strategy(document.source_type)
        raw_chunks = strategy(document)

        # Post-process: filter empty, enforce size limits
        result = []
        for chunk in raw_chunks:
            if len(chunk.content.strip()) < MIN_CHUNK_CHARS:
                continue
            if len(chunk.content) > MAX_CHUNK_CHARS:
                result.extend(self._split_oversized(chunk))
            else:
                result.append(chunk)

        logger.debug(
            "Chunked document",
            doc_id=document.id,
            source_type=document.source_type.value,
            chunk_count=len(result),
        )

        return result

    def _get_strategy(self, source_type: SourceType):
        """Route to the correct chunking strategy."""
        strategies = {
            SourceType.GITHUB_PR: self._chunk_pr,
            SourceType.GITHUB_COMMIT: self._chunk_commit,
            SourceType.GITHUB_ISSUE: self._chunk_ticket,
            SourceType.GITHUB_FILE: self._chunk_code,
            SourceType.JIRA_TICKET: self._chunk_ticket,
            SourceType.JIRA_EPIC: self._chunk_ticket,
            SourceType.SLACK_THREAD: self._chunk_slack_thread,
            SourceType.SLACK_MESSAGE: self._chunk_slack_message,
            SourceType.CONFLUENCE_PAGE: self._chunk_doc,
            SourceType.NOTION_PAGE: self._chunk_doc,
            SourceType.DOCUMENT: self._chunk_doc,
        }
        return strategies.get(source_type, self._chunk_default)

    # ── PR Strategy ──────────────────────────────────────────────────────

    def _chunk_pr(self, doc: SourceDocument) -> list[Chunk]:
        """
        PR chunking: title+description as one chunk.
        If the content contains review threads (separated by markers), split those out.
        """
        meta = self._build_metadata(doc)
        chunks = []

        # The main PR body is one chunk
        chunks.append(
            Chunk(
                document_id=doc.id,
                tenant_id=doc.tenant_id,
                content=doc.content,
                chunk_type=ChunkType.PR_DESCRIPTION,
                metadata=meta,
            )
        )

        return chunks

    # ── Ticket Strategy ──────────────────────────────────────────────────

    def _chunk_ticket(self, doc: SourceDocument) -> list[Chunk]:
        """Tickets: keep the whole thing as one chunk. Context is king."""
        meta = self._build_metadata(doc)
        return [
            Chunk(
                document_id=doc.id,
                tenant_id=doc.tenant_id,
                content=doc.content,
                chunk_type=ChunkType.TICKET_FULL,
                metadata=meta,
            )
        ]

    # ── Slack Strategy ───────────────────────────────────────────────────

    def _chunk_slack_thread(self, doc: SourceDocument) -> list[Chunk]:
        """Slack threads: keep entire thread as one atomic chunk."""
        meta = self._build_metadata(doc)
        return [
            Chunk(
                document_id=doc.id,
                tenant_id=doc.tenant_id,
                content=doc.content,
                chunk_type=ChunkType.SLACK_THREAD,
                metadata=meta,
            )
        ]

    def _chunk_slack_message(self, doc: SourceDocument) -> list[Chunk]:
        """Standalone Slack messages: one chunk per message."""
        meta = self._build_metadata(doc)
        return [
            Chunk(
                document_id=doc.id,
                tenant_id=doc.tenant_id,
                content=doc.content,
                chunk_type=ChunkType.SLACK_THREAD,
                metadata=meta,
            )
        ]

    # ── Code Strategy ────────────────────────────────────────────────────

    def _chunk_code(self, doc: SourceDocument) -> list[Chunk]:
        """
        Code files: chunk by function/class using regex-based extraction.
        Falls back to fixed-size chunks if parsing fails.
        """
        meta = self._build_metadata(doc)
        language = doc.metadata.get("language", "")

        if language in ("python", "py"):
            return self._chunk_python_code(doc, meta)
        elif language in ("javascript", "typescript", "js", "ts"):
            return self._chunk_js_code(doc, meta)
        else:
            # Generic: split by blank-line-separated blocks
            return self._chunk_by_paragraphs(doc, meta, ChunkType.CODE_MODULE)

    def _chunk_python_code(
        self, doc: SourceDocument, meta: ChunkMetadata
    ) -> list[Chunk]:
        """Extract Python functions and classes as chunks."""
        chunks: list[Chunk] = []
        # Regex for top-level functions and classes
        pattern = re.compile(
            r"^((?:class|def|async\s+def)\s+\w+.*?)(?=\n(?:class|def|async\s+def)\s|\Z)",
            re.MULTILINE | re.DOTALL,
        )

        for match in pattern.finditer(doc.content):
            block = match.group(1).strip()
            if len(block) < MIN_CHUNK_CHARS:
                continue

            # Determine if it's a class or function
            chunk_type = (
                ChunkType.CODE_CLASS
                if block.startswith("class ")
                else ChunkType.CODE_FUNCTION
            )

            chunks.append(
                Chunk(
                    document_id=doc.id,
                    tenant_id=doc.tenant_id,
                    content=block,
                    chunk_type=chunk_type,
                    metadata=meta,
                )
            )

        if not chunks:
            # Fallback: whole file as one chunk
            chunks.append(
                Chunk(
                    document_id=doc.id,
                    tenant_id=doc.tenant_id,
                    content=doc.content,
                    chunk_type=ChunkType.CODE_MODULE,
                    metadata=meta,
                )
            )

        return chunks

    def _chunk_js_code(
        self, doc: SourceDocument, meta: ChunkMetadata
    ) -> list[Chunk]:
        """Extract JS/TS functions and classes as chunks."""
        chunks: list[Chunk] = []
        # Simplified regex for exported functions, classes, const arrows
        pattern = re.compile(
            r"^((?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function|class|const)\s+\w+.*?)(?=\n(?:export|function|class|const)\s|\Z)",
            re.MULTILINE | re.DOTALL,
        )

        for match in pattern.finditer(doc.content):
            block = match.group(1).strip()
            if len(block) < MIN_CHUNK_CHARS:
                continue
            chunks.append(
                Chunk(
                    document_id=doc.id,
                    tenant_id=doc.tenant_id,
                    content=block,
                    chunk_type=ChunkType.CODE_FUNCTION,
                    metadata=meta,
                )
            )

        if not chunks:
            chunks.append(
                Chunk(
                    document_id=doc.id,
                    tenant_id=doc.tenant_id,
                    content=doc.content,
                    chunk_type=ChunkType.CODE_MODULE,
                    metadata=meta,
                )
            )

        return chunks

    # ── Document Strategy ────────────────────────────────────────────────

    def _chunk_doc(self, doc: SourceDocument) -> list[Chunk]:
        """
        Documentation: split by H2/H3 section headers.
        Each section becomes a chunk with the header as context.
        """
        meta = self._build_metadata(doc)

        # Split on markdown headers (## or ###)
        sections = re.split(r"(?=^#{2,3}\s)", doc.content, flags=re.MULTILINE)

        chunks = []
        for section in sections:
            section = section.strip()
            if not section:
                continue

            chunks.append(
                Chunk(
                    document_id=doc.id,
                    tenant_id=doc.tenant_id,
                    content=section,
                    chunk_type=ChunkType.DOC_SECTION,
                    metadata=meta,
                )
            )

        # If no sections found, keep as one chunk
        if not chunks:
            chunks.append(
                Chunk(
                    document_id=doc.id,
                    tenant_id=doc.tenant_id,
                    content=doc.content,
                    chunk_type=ChunkType.DOC_FULL,
                    metadata=meta,
                )
            )

        return chunks

    # ── Commit Strategy ──────────────────────────────────────────────────

    def _chunk_commit(self, doc: SourceDocument) -> list[Chunk]:
        """Commit messages: one chunk per commit."""
        meta = self._build_metadata(doc)
        return [
            Chunk(
                document_id=doc.id,
                tenant_id=doc.tenant_id,
                content=doc.content,
                chunk_type=ChunkType.COMMIT_MESSAGE,
                metadata=meta,
            )
        ]

    # ── Fallback ─────────────────────────────────────────────────────────

    def _chunk_default(self, doc: SourceDocument) -> list[Chunk]:
        """Default: try section-based, then fall back to one chunk."""
        meta = self._build_metadata(doc)
        return self._chunk_by_paragraphs(doc, meta, ChunkType.DOC_SECTION)

    def _chunk_by_paragraphs(
        self,
        doc: SourceDocument,
        meta: ChunkMetadata,
        chunk_type: ChunkType,
    ) -> list[Chunk]:
        """Split by double-newlines (paragraphs), merging small ones."""
        paragraphs = re.split(r"\n\s*\n", doc.content)
        chunks: list[Chunk] = []
        current = ""

        for para in paragraphs:
            para = para.strip()
            if not para:
                continue

            if len(current) + len(para) < MAX_CHUNK_CHARS:
                current += "\n\n" + para if current else para
            else:
                if current:
                    chunks.append(
                        Chunk(
                            document_id=doc.id,
                            tenant_id=doc.tenant_id,
                            content=current,
                            chunk_type=chunk_type,
                            metadata=meta,
                        )
                    )
                current = para

        if current:
            chunks.append(
                Chunk(
                    document_id=doc.id,
                    tenant_id=doc.tenant_id,
                    content=current,
                    chunk_type=chunk_type,
                    metadata=meta,
                )
            )

        return chunks

    # ── Helpers ──────────────────────────────────────────────────────────

    def _build_metadata(self, doc: SourceDocument) -> ChunkMetadata:
        """Build ChunkMetadata from a SourceDocument."""
        now = datetime.now(timezone.utc)
        age_days = (now - doc.created_at.replace(tzinfo=timezone.utc)).days

        return ChunkMetadata(
            source_type=doc.source_type,
            source_id=doc.source_id,
            source_url=doc.source_url,
            author=doc.author,
            timestamp=doc.created_at,
            age_days=age_days,
            repo=doc.metadata.get("repo"),
            service=doc.metadata.get("service"),
            tags=doc.metadata.get("labels", []) + doc.metadata.get("tags", []),
            staleness=StalenessScore(),  # Computed later by TemporalTagger
            linked_entities=doc.linked_entities,
            permissions=doc.permissions,
            language=doc.metadata.get("language"),
        )

    def _split_oversized(self, chunk: Chunk) -> list[Chunk]:
        """Split an oversized chunk into smaller pieces at paragraph boundaries."""
        parts = re.split(r"\n\s*\n", chunk.content)
        result: list[Chunk] = []
        current = ""

        for part in parts:
            if len(current) + len(part) < MAX_CHUNK_CHARS:
                current += "\n\n" + part if current else part
            else:
                if current:
                    result.append(
                        Chunk(
                            document_id=chunk.document_id,
                            tenant_id=chunk.tenant_id,
                            content=current,
                            chunk_type=chunk.chunk_type,
                            metadata=chunk.metadata,
                        )
                    )
                current = part

        if current:
            result.append(
                Chunk(
                    document_id=chunk.document_id,
                    tenant_id=chunk.tenant_id,
                    content=current,
                    chunk_type=chunk.chunk_type,
                    metadata=chunk.metadata,
                )
            )

        return result if result else [chunk]
