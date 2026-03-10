"""
Embeddings — Generate and manage vector embeddings using local models.

Uses Ollama's embedding endpoint (nomic-embed-text by default)
for semantic search over memories and facts.
"""

import httpx
import numpy as np
from typing import Optional


class EmbeddingEngine:
    """Generates embeddings using a local model via Ollama."""

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "nomic-embed-text",
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.client = httpx.AsyncClient(timeout=30.0)
        self._dimensions: Optional[int] = None

    async def embed(self, text: str) -> list[float]:
        """Generate an embedding vector for the given text."""
        url = f"{self.base_url}/api/embed"

        payload = {
            "model": self.model,
            "input": text,
        }

        resp = await self.client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()

        embedding = data["embeddings"][0]
        self._dimensions = len(embedding)
        return embedding

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Generate embeddings for multiple texts."""
        # Ollama supports batch embedding
        url = f"{self.base_url}/api/embed"

        payload = {
            "model": self.model,
            "input": texts,
        }

        resp = await self.client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()

        return data["embeddings"]

    @staticmethod
    def cosine_similarity(a: list[float], b: list[float]) -> float:
        """Compute cosine similarity between two vectors."""
        a_np = np.array(a, dtype=np.float32)
        b_np = np.array(b, dtype=np.float32)

        dot = np.dot(a_np, b_np)
        norm_a = np.linalg.norm(a_np)
        norm_b = np.linalg.norm(b_np)

        if norm_a == 0 or norm_b == 0:
            return 0.0

        return float(dot / (norm_a * norm_b))

    @staticmethod
    def find_most_similar(
        query_embedding: list[float],
        candidates: list[tuple[str, list[float]]],
        top_k: int = 5,
    ) -> list[tuple[str, float]]:
        """Find the top-k most similar candidates to a query embedding."""
        scores = []
        for candidate_id, candidate_emb in candidates:
            sim = EmbeddingEngine.cosine_similarity(query_embedding, candidate_emb)
            scores.append((candidate_id, sim))

        scores.sort(key=lambda x: x[1], reverse=True)
        return scores[:top_k]

    @property
    def dimensions(self) -> Optional[int]:
        return self._dimensions

    async def close(self):
        await self.client.aclose()
