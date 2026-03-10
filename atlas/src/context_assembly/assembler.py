"""
Context Assembler — The core of Atlas.

Takes a query through:
  1. Analysis (classify, decompose)
  2. Multi-source retrieval (vector, graph, keyword)
  3. Full-document expansion (load parent docs, not snippets)
  4. Token budget management (fit within context window)

Key insight: when a chunk is relevant, load the WHOLE parent document.
A PR description that mentions auth is more useful as a complete PR
(title + description + key comments) than as a 500-token excerpt.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import redis.asyncio as redis
import tiktoken

from src.core.config import get_settings
from src.core.database import get_redis
from src.core.logging import get_logger
from src.core.models import (
    AssembledContext,
    Chunk,
    ChunkMetadata,
    ChunkType,
    QueryFilters,
    QueryRequest,
    QuestionType,
    RetrievedContext,
    RetrievalPlan,
    SearchStrategy,
    SourceType,
    StalenessScore,
)
from src.context_assembly.analyzer import QueryAnalyzer
from src.processing.embedding.pipeline import EmbeddingPipeline, get_embedder
from src.processing.graph.builder import KnowledgeGraphBuilder
from src.processing.temporal.tagger import TemporalTagger

logger = get_logger(__name__)

# Token counting
ENCODING = tiktoken.get_encoding("cl100k_base")

# Cache TTL for context results (5 minutes)
CONTEXT_CACHE_TTL = 300


class ContextAssembler:
    """
    Assembles the optimal context for answering a query.

    This is the hardest engineering problem and the core of Atlas.
    """

    def __init__(self, tenant_id: str):
        self.tenant_id = tenant_id
        self.analyzer = QueryAnalyzer()
        self.embedding_pipeline = EmbeddingPipeline(tenant_id)
        self.graph_builder = KnowledgeGraphBuilder(tenant_id)
        self.temporal_tagger = TemporalTagger(tenant_id)
        self.embedder = get_embedder()
        settings = get_settings()
        self.max_tokens = settings.max_context_tokens
        self.max_results = settings.max_retrieval_results

    async def assemble(self, request: QueryRequest) -> AssembledContext:
        """
        Full context assembly pipeline.

        1. Check cache
        2. Analyze query
        3. Execute retrieval plan
        4. Expand to full documents
        5. Rank and budget
        6. Cache result
        """
        # Check cache
        cached = await self._check_cache(request.query)
        if cached:
            logger.info("Context cache hit", query=request.query[:60])
            return cached

        # Step 1: Analyze the query
        plan = self.analyzer.analyze(request.query)
        logger.info("Retrieval plan built", strategies=len(plan.search_strategies))

        # Step 2: Execute all retrieval strategies
        all_contexts = await self._execute_plan(request, plan)

        # Step 3: Deduplicate
        all_contexts = self._deduplicate(all_contexts)

        # Step 4: Apply permission filtering
        all_contexts = self._filter_permissions(all_contexts, request.user_id)

        # Step 5: Rank by relevance × recency × entity overlap
        ranked = self._rank_contexts(all_contexts, request.query, plan.question_type)

        # Step 6: Full-document expansion
        settings = get_settings()
        if settings.full_document_expansion:
            ranked = await self._expand_to_full_documents(ranked)

        # Step 7: Fit within token budget
        final, total_tokens = self._fit_to_budget(ranked)

        result = AssembledContext(
            query=request,
            question_type=plan.question_type,
            contexts=final,
            total_tokens=total_tokens,
            retrieval_plan=plan,
            metadata={
                "candidates_found": len(all_contexts),
                "after_ranking": len(ranked),
                "final_count": len(final),
            },
        )

        # Cache the result
        await self._cache_result(request.query, result)

        logger.info(
            "Context assembled",
            question_type=plan.question_type.value,
            candidates=len(all_contexts),
            final=len(final),
            tokens=total_tokens,
        )

        return result

    # ── Retrieval Execution ──────────────────────────────────────────────

    async def _execute_plan(
        self, request: QueryRequest, plan: RetrievalPlan
    ) -> list[RetrievedContext]:
        """Execute all strategies in the retrieval plan."""
        all_results: list[RetrievedContext] = []

        for strategy in plan.search_strategies:
            try:
                if strategy.strategy_type == "vector":
                    results = await self._vector_search(request, strategy)
                elif strategy.strategy_type == "graph":
                    results = await self._graph_search(request, strategy)
                elif strategy.strategy_type == "keyword":
                    results = await self._keyword_search(request, strategy)
                else:
                    logger.warning("Unknown strategy", type=strategy.strategy_type)
                    continue

                all_results.extend(results)

            except Exception as e:
                logger.error(
                    "Strategy failed",
                    strategy=strategy.strategy_type,
                    error=str(e),
                )
                continue

        return all_results

    async def _vector_search(
        self, request: QueryRequest, strategy: SearchStrategy
    ) -> list[RetrievedContext]:
        """Execute a vector similarity search."""
        query_text = strategy.params.get("query", request.query)
        limit = strategy.params.get("limit", 20)
        filters = strategy.params.get("filters")

        # Apply user-provided filters
        if request.filters:
            filters = filters or {}
            if request.filters.repos:
                filters["repo"] = request.filters.repos[0]  # TODO: multi-value
            if request.filters.source_types:
                filters["source_type"] = request.filters.source_types[0].value

        # Embed the query
        query_embeddings = await self.embedder.embed_batch([query_text])
        query_embedding = query_embeddings[0]

        # Search Qdrant
        results = await self.embedding_pipeline.search(
            query_embedding=query_embedding,
            limit=limit,
            filters=filters,
        )

        contexts = []
        for r in results:
            payload = r["payload"]
            chunk = self._payload_to_chunk(r["id"], payload)
            contexts.append(
                RetrievedContext(
                    chunk=chunk,
                    relevance_score=r["score"],
                    retrieval_method="vector",
                )
            )

        return contexts

    async def _graph_search(
        self, request: QueryRequest, strategy: SearchStrategy
    ) -> list[RetrievedContext]:
        """Execute a knowledge graph search."""
        operation = strategy.params.get("operation", "related_content")
        query = strategy.params.get("query", request.query)

        results: list[dict[str, Any]] = []

        if operation == "find_experts":
            # Extract the topic from the query
            topic = self._extract_topic(query)
            results = await self.graph_builder.find_experts(topic)

            # Convert expert results to pseudo-chunks for context
            contexts = []
            for r in results:
                content = (
                    f"Expert: @{r['person']} — "
                    f"Authored {r.get('authored_prs', 0)} PRs, "
                    f"Reviewed {r.get('reviewed_prs', 0)} PRs, "
                    f"Participated in {r.get('slack_threads', 0)} Slack threads "
                    f"(expertise score: {r.get('score', 0)})"
                )
                chunk = Chunk(
                    document_id="graph_result",
                    tenant_id=self.tenant_id,
                    content=content,
                    chunk_type=ChunkType.DOC_SECTION,
                    metadata=ChunkMetadata(
                        source_type=SourceType.DOCUMENT,
                        source_id=f"expert:{r['person']}",
                        author="atlas_graph",
                        timestamp=request.query  # not a timestamp, but unused
                        and __import__("datetime").datetime.now(
                            __import__("datetime").timezone.utc
                        ),
                    ),
                )
                contexts.append(
                    RetrievedContext(
                        chunk=chunk,
                        relevance_score=min(r.get("score", 0) / 10.0, 1.0),
                        retrieval_method="graph:experts",
                    )
                )
            return contexts

        elif operation == "decision_chain":
            entities = self.analyzer.extract_key_entities(query)
            for ticket_id in entities.get("tickets", []):
                results.extend(
                    await self.graph_builder.find_decision_chain(ticket_id)
                )
            for service in entities.get("services", []):
                results.extend(
                    await self.graph_builder.find_related_content(service)
                )

        elif operation == "service_overview":
            topic = self._extract_topic(query)
            overview = await self.graph_builder.get_service_overview(topic)
            content = json.dumps(overview, indent=2, default=str)
            chunk = Chunk(
                document_id="graph_result",
                tenant_id=self.tenant_id,
                content=f"Service overview for '{topic}':\n{content}",
                chunk_type=ChunkType.DOC_SECTION,
                metadata=ChunkMetadata(
                    source_type=SourceType.DOCUMENT,
                    source_id=f"overview:{topic}",
                    author="atlas_graph",
                    timestamp=__import__("datetime").datetime.now(
                        __import__("datetime").timezone.utc
                    ),
                ),
            )
            return [
                RetrievedContext(
                    chunk=chunk,
                    relevance_score=0.8,
                    retrieval_method="graph:overview",
                )
            ]

        elif operation == "related_content":
            entities = self.analyzer.extract_key_entities(query)
            for entity_list in entities.values():
                for entity_id in entity_list:
                    results.extend(
                        await self.graph_builder.find_related_content(entity_id)
                    )

        # Convert graph results to RetrievedContext
        contexts = []
        for r in results:
            content = f"[{r.get('type', 'Unknown')}] {r.get('title', r.get('id', ''))}"
            if r.get("url"):
                content += f"\nURL: {r['url']}"
            if r.get("created_at"):
                content += f"\nDate: {r['created_at']}"

            chunk = Chunk(
                document_id="graph_result",
                tenant_id=self.tenant_id,
                content=content,
                chunk_type=ChunkType.DOC_SECTION,
                metadata=ChunkMetadata(
                    source_type=SourceType.DOCUMENT,
                    source_id=r.get("id", "unknown"),
                    author="atlas_graph",
                    timestamp=__import__("datetime").datetime.now(
                        __import__("datetime").timezone.utc
                    ),
                ),
            )
            contexts.append(
                RetrievedContext(
                    chunk=chunk,
                    relevance_score=0.6,
                    retrieval_method=f"graph:{operation}",
                )
            )

        return contexts

    async def _keyword_search(
        self, request: QueryRequest, strategy: SearchStrategy
    ) -> list[RetrievedContext]:
        """
        Full-text keyword search via Qdrant payload filtering.
        For MVP, we use Qdrant's text matching; in production,
        this would use PostgreSQL full-text search.
        """
        # For now, vector search with the same query handles this
        return await self._vector_search(request, strategy)

    # ── Ranking ──────────────────────────────────────────────────────────

    def _rank_contexts(
        self,
        contexts: list[RetrievedContext],
        query: str,
        question_type: QuestionType,
    ) -> list[RetrievedContext]:
        """
        Rank contexts by: relevance × recency × entity overlap.
        """
        query_entities = self.analyzer.extract_key_entities(query)
        all_query_entities = set()
        for entity_list in query_entities.values():
            all_query_entities.update(e.lower() for e in entity_list)

        for ctx in contexts:
            base_score = ctx.relevance_score

            # Recency boost (newer content gets a boost)
            staleness = ctx.chunk.metadata.staleness.score
            recency_factor = 1.0 - (staleness * 0.3)  # Max 30% penalty for stale

            # Entity overlap boost
            chunk_entities = {
                ref.entity_id.lower() for ref in ctx.chunk.metadata.linked_entities
            }
            overlap = len(all_query_entities & chunk_entities)
            entity_factor = 1.0 + (overlap * 0.1)  # 10% boost per matching entity

            # Source type boost based on question type
            type_factor = self._source_type_boost(
                ctx.chunk.metadata.source_type, question_type
            )

            ctx.relevance_score = base_score * recency_factor * entity_factor * type_factor

        # Sort by final score
        contexts.sort(key=lambda c: c.relevance_score, reverse=True)

        # Limit to max results
        return contexts[: self.max_results]

    @staticmethod
    def _source_type_boost(source_type: SourceType, question_type: QuestionType) -> float:
        """Boost certain source types based on question type."""
        boosts = {
            QuestionType.WHY: {
                SourceType.GITHUB_PR: 1.3,
                SourceType.SLACK_THREAD: 1.2,
                SourceType.JIRA_TICKET: 1.1,
            },
            QuestionType.HOW: {
                SourceType.DOCUMENT: 1.3,
                SourceType.GITHUB_PR: 1.1,
                SourceType.GITHUB_FILE: 1.2,
            },
            QuestionType.WHAT_BROKE: {
                SourceType.SLACK_THREAD: 1.3,
                SourceType.GITHUB_PR: 1.2,
            },
        }

        type_boosts = boosts.get(question_type, {})
        return type_boosts.get(source_type, 1.0)

    # ── Full Document Expansion ──────────────────────────────────────────

    async def _expand_to_full_documents(
        self, contexts: list[RetrievedContext]
    ) -> list[RetrievedContext]:
        """
        When a chunk is relevant, try to load the FULL parent document.
        A complete PR (title + description + comments) is more useful
        than a 500-token excerpt.
        """
        # Group by document_id to avoid loading the same doc multiple times
        doc_ids_seen: set[str] = set()

        for ctx in contexts:
            doc_id = ctx.chunk.document_id
            if doc_id in doc_ids_seen or doc_id == "graph_result":
                continue
            doc_ids_seen.add(doc_id)

            # For now, the chunk content IS the expanded content
            # In production, this would load the full SourceDocument from PostgreSQL
            # and reconstruct the complete PR/thread/doc
            ctx.expanded_content = ctx.chunk.content

        return contexts

    # ── Token Budget ─────────────────────────────────────────────────────

    def _fit_to_budget(
        self, contexts: list[RetrievedContext]
    ) -> tuple[list[RetrievedContext], int]:
        """
        Fit contexts within the token budget.

        Priority order:
          1. Most relevant first
          2. Graceful degradation — truncate content, don't drop entire sources
        """
        budget = self.max_tokens
        total_tokens = 0
        selected: list[RetrievedContext] = []

        for ctx in contexts:
            content = ctx.expanded_content or ctx.chunk.content
            tokens = self._count_tokens(content)

            if total_tokens + tokens <= budget:
                selected.append(ctx)
                total_tokens += tokens
            elif total_tokens < budget * 0.95:
                # We have some room — truncate this content to fit
                remaining = budget - total_tokens
                truncated = self._truncate_to_tokens(content, remaining)
                ctx.chunk.content = truncated
                ctx.expanded_content = truncated
                selected.append(ctx)
                total_tokens += remaining
                break
            else:
                break

        return selected, total_tokens

    @staticmethod
    def _count_tokens(text: str) -> int:
        """Count tokens in a string."""
        return len(ENCODING.encode(text))

    @staticmethod
    def _truncate_to_tokens(text: str, max_tokens: int) -> str:
        """Truncate text to a maximum number of tokens."""
        tokens = ENCODING.encode(text)
        if len(tokens) <= max_tokens:
            return text
        truncated_tokens = tokens[:max_tokens]
        return ENCODING.decode(truncated_tokens) + "\n\n[... truncated]"

    # ── Deduplication ────────────────────────────────────────────────────

    @staticmethod
    def _deduplicate(contexts: list[RetrievedContext]) -> list[RetrievedContext]:
        """Remove duplicate chunks (same source_id)."""
        seen: set[str] = set()
        unique: list[RetrievedContext] = []

        for ctx in contexts:
            key = ctx.chunk.metadata.source_id
            if key not in seen:
                seen.add(key)
                unique.append(ctx)

        return unique

    # ── Permission Filtering ─────────────────────────────────────────────

    @staticmethod
    def _filter_permissions(
        contexts: list[RetrievedContext], user_id: str
    ) -> list[RetrievedContext]:
        """
        Filter contexts based on user permissions.

        TODO: In production, this calls GitHub/Jira/Slack APIs to check
        the user's actual access. For MVP, we pass through.
        """
        # MVP: no filtering (all users in a tenant can see all tenant data)
        return contexts

    # ── Cache ────────────────────────────────────────────────────────────

    async def _check_cache(self, query: str) -> AssembledContext | None:
        """Check Redis cache for a similar query."""
        try:
            r = await get_redis()
            cache_key = f"atlas:{self.tenant_id}:context:{self._query_hash(query)}"
            cached = await r.get(cache_key)
            if cached:
                return AssembledContext.model_validate_json(cached)
        except Exception:
            pass
        return None

    async def _cache_result(self, query: str, result: AssembledContext) -> None:
        """Cache an assembled context."""
        try:
            r = await get_redis()
            cache_key = f"atlas:{self.tenant_id}:context:{self._query_hash(query)}"
            await r.setex(
                cache_key,
                CONTEXT_CACHE_TTL,
                result.model_dump_json(),
            )
        except Exception as e:
            logger.debug("Cache write failed", error=str(e))

    @staticmethod
    def _query_hash(query: str) -> str:
        """Hash a query for cache key."""
        return hashlib.sha256(query.lower().strip().encode()).hexdigest()[:16]

    # ── Helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def _extract_topic(query: str) -> str:
        """Extract the main topic from a query (simple heuristic)."""
        # Remove question words and common filler
        import re

        cleaned = re.sub(
            r"\b(who|what|where|when|why|how|is|are|was|were|do|does|did|"
            r"can|could|should|would|the|a|an|in|on|for|about|of|with|"
            r"knows|most|best|expert)\b",
            "",
            query.lower(),
        )
        # Return the longest remaining word/phrase
        words = [w.strip() for w in cleaned.split() if len(w.strip()) > 2]
        return " ".join(words[:3]) if words else query[:50]

    @staticmethod
    def _payload_to_chunk(chunk_id: str, payload: dict[str, Any]) -> Chunk:
        """Convert a Qdrant payload back to a Chunk object."""
        from datetime import datetime

        timestamp = payload.get("timestamp", datetime.utcnow().isoformat())
        if isinstance(timestamp, str):
            try:
                timestamp = datetime.fromisoformat(timestamp.rstrip("Z"))
            except (ValueError, TypeError):
                timestamp = datetime.utcnow()

        return Chunk(
            id=chunk_id,
            document_id=payload.get("document_id", ""),
            tenant_id=payload.get("tenant_id", ""),
            content=payload.get("content", ""),
            chunk_type=ChunkType(payload.get("chunk_type", "doc_section")),
            metadata=ChunkMetadata(
                source_type=SourceType(payload.get("source_type", "document")),
                source_id=payload.get("source_id", ""),
                source_url=payload.get("source_url", ""),
                author=payload.get("author", ""),
                timestamp=timestamp,
                age_days=payload.get("age_days", 0),
                repo=payload.get("repo"),
                service=payload.get("service"),
                tags=payload.get("tags", []),
                staleness=StalenessScore(
                    score=payload.get("staleness_score", 0.0),
                    reason=payload.get("staleness_reason", ""),
                ),
                language=payload.get("language"),
            ),
        )
