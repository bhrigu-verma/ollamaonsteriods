"""
Embedding Pipeline — Generate vectors and store in Qdrant.

Supports multiple embedding providers (Voyage AI, OpenAI).
Handles batching, rate limiting, and Qdrant upsert.

Qdrant collection per tenant: atlas_{tenant_id}_vectors
Each point stores the embedding + full ChunkMetadata as payload
for metadata filtering at query time.
"""

from __future__ import annotations

import asyncio
from typing import Any

from qdrant_client.models import (
    Distance,
    PointStruct,
    VectorParams,
    PayloadSchemaType,
)

from src.core.config import get_settings
from src.core.database import get_qdrant
from src.core.exceptions import EmbeddingError
from src.core.logging import get_logger
from src.core.models import Chunk

logger = get_logger(__name__)

EMBEDDING_BATCH_SIZE = 64  # Most APIs support up to 128, but 64 is safer


class EmbeddingProvider:
    """Abstract embedding provider with batching."""

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


class VoyageEmbedder(EmbeddingProvider):
    """Voyage AI embeddings — optimized for code and technical content."""

    def __init__(self):
        settings = get_settings()
        self.api_key = settings.voyage_api_key.get_secret_value()
        self.model = settings.voyage_model

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        import voyageai

        client = voyageai.AsyncClient(api_key=self.api_key)
        try:
            result = await client.embed(
                texts=texts,
                model=self.model,
                input_type="document",
            )
            return result.embeddings
        except Exception as e:
            raise EmbeddingError(str(e), provider="voyage") from e


class OpenAIEmbedder(EmbeddingProvider):
    """OpenAI text-embedding-3-large."""

    def __init__(self):
        settings = get_settings()
        self.api_key = settings.openai_api_key.get_secret_value()
        self.model = settings.openai_embedding_model

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        import httpx

        async with httpx.AsyncClient() as client:
            try:
                response = await client.post(
                    "https://api.openai.com/v1/embeddings",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json={"input": texts, "model": self.model},
                    timeout=60.0,
                )
                response.raise_for_status()
                data = response.json()
                return [item["embedding"] for item in data["data"]]
            except Exception as e:
                raise EmbeddingError(str(e), provider="openai") from e


def get_embedder() -> EmbeddingProvider:
    """Factory: get the configured embedding provider."""
    settings = get_settings()
    if settings.embedding_provider == "voyage":
        return VoyageEmbedder()
    elif settings.embedding_provider == "openai":
        return OpenAIEmbedder()
    else:
        raise EmbeddingError(f"Unknown provider: {settings.embedding_provider}")


class EmbeddingPipeline:
    """
    End-to-end pipeline: chunks → embeddings → Qdrant.

    Handles:
      - Batch embedding with rate limiting
      - Qdrant collection creation with metadata indexes
      - Upsert with full metadata payload
    """

    def __init__(self, tenant_id: str):
        self.tenant_id = tenant_id
        self.embedder = get_embedder()
        self.collection_name = f"atlas_{tenant_id}_vectors"

    async def ensure_collection(self) -> None:
        """Create Qdrant collection if it doesn't exist."""
        settings = get_settings()
        qdrant = await get_qdrant()

        collections = await qdrant.get_collections()
        existing = {c.name for c in collections.collections}

        if self.collection_name not in existing:
            await qdrant.create_collection(
                collection_name=self.collection_name,
                vectors_config=VectorParams(
                    size=settings.embedding_dimension,
                    distance=Distance.COSINE,
                ),
            )

            # Create payload indexes for efficient filtering
            for field, schema_type in [
                ("source_type", PayloadSchemaType.KEYWORD),
                ("repo", PayloadSchemaType.KEYWORD),
                ("author", PayloadSchemaType.KEYWORD),
                ("service", PayloadSchemaType.KEYWORD),
                ("age_days", PayloadSchemaType.INTEGER),
                ("timestamp", PayloadSchemaType.DATETIME),
            ]:
                await qdrant.create_payload_index(
                    collection_name=self.collection_name,
                    field_name=field,
                    field_schema=schema_type,
                )

            logger.info("Qdrant collection created", collection=self.collection_name)

    async def embed_and_store(self, chunks: list[Chunk]) -> int:
        """
        Embed a list of chunks and upsert into Qdrant.
        Returns the number of chunks stored.
        """
        if not chunks:
            return 0

        await self.ensure_collection()

        stored = 0
        # Process in batches
        for i in range(0, len(chunks), EMBEDDING_BATCH_SIZE):
            batch = chunks[i : i + EMBEDDING_BATCH_SIZE]
            texts = [c.content for c in batch]

            try:
                embeddings = await self.embedder.embed_batch(texts)
            except EmbeddingError:
                logger.error("Embedding batch failed", batch_start=i)
                continue

            # Build Qdrant points
            points = []
            for chunk, embedding in zip(batch, embeddings):
                chunk.embedding = embedding

                payload = self._build_payload(chunk)
                points.append(
                    PointStruct(
                        id=chunk.id,
                        vector=embedding,
                        payload=payload,
                    )
                )

            # Upsert to Qdrant
            qdrant = await get_qdrant()
            await qdrant.upsert(
                collection_name=self.collection_name,
                points=points,
            )
            stored += len(points)

            # Brief pause between batches to respect rate limits
            if i + EMBEDDING_BATCH_SIZE < len(chunks):
                await asyncio.sleep(0.1)

        logger.info(
            "Chunks embedded and stored",
            tenant=self.tenant_id,
            total=len(chunks),
            stored=stored,
        )

        return stored

    async def delete_by_document(self, document_id: str) -> None:
        """Delete all chunks for a document (for re-processing)."""
        qdrant = await get_qdrant()
        from qdrant_client.models import Filter, FieldCondition, MatchValue

        await qdrant.delete(
            collection_name=self.collection_name,
            points_selector=Filter(
                must=[
                    FieldCondition(
                        key="document_id",
                        match=MatchValue(value=document_id),
                    )
                ]
            ),
        )

    async def search(
        self,
        query_embedding: list[float],
        limit: int = 20,
        filters: dict[str, Any] | None = None,
        score_threshold: float = 0.3,
    ) -> list[dict[str, Any]]:
        """
        Search for similar chunks.

        Returns list of {id, score, payload} dicts.
        """
        qdrant = await get_qdrant()
        from qdrant_client.models import Filter, FieldCondition, MatchValue

        qdrant_filter = None
        if filters:
            conditions = []
            for key, value in filters.items():
                if value is not None:
                    conditions.append(
                        FieldCondition(key=key, match=MatchValue(value=value))
                    )
            if conditions:
                qdrant_filter = Filter(must=conditions)

        results = await qdrant.search(
            collection_name=self.collection_name,
            query_vector=query_embedding,
            limit=limit,
            query_filter=qdrant_filter,
            score_threshold=score_threshold,
        )

        return [
            {
                "id": str(r.id),
                "score": r.score,
                "payload": r.payload,
            }
            for r in results
        ]

    @staticmethod
    def _build_payload(chunk: Chunk) -> dict[str, Any]:
        """Build Qdrant payload from chunk metadata."""
        meta = chunk.metadata
        return {
            "document_id": chunk.document_id,
            "tenant_id": chunk.tenant_id,
            "content": chunk.content,
            "chunk_type": chunk.chunk_type.value,
            "source_type": meta.source_type.value,
            "source_id": meta.source_id,
            "source_url": meta.source_url,
            "author": meta.author,
            "timestamp": meta.timestamp.isoformat(),
            "age_days": meta.age_days,
            "repo": meta.repo,
            "service": meta.service,
            "tags": meta.tags,
            "staleness_score": meta.staleness.score,
            "staleness_reason": meta.staleness.reason,
            "is_likely_outdated": meta.staleness.score > 0.7,
            "linked_entities": [e.model_dump() for e in meta.linked_entities],
            "permissions": [p.model_dump() for p in meta.permissions],
            "language": meta.language,
        }
