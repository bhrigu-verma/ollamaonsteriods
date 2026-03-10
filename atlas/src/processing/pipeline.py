"""
Processing Pipeline — Orchestrates the full processing flow.

Takes a SourceDocument through:
  1. Chunking (semantic)
  2. Entity linking (cross-references)
  3. Temporal tagging (staleness)
  4. Embedding + storage (Qdrant)
  5. Graph ingestion (Neo4j)
"""

from __future__ import annotations

from src.core.logging import get_logger
from src.core.models import Chunk, SourceDocument
from src.processing.chunking.chunker import SemanticChunker
from src.processing.embedding.pipeline import EmbeddingPipeline
from src.processing.entity_linking.linker import EntityLinker
from src.processing.graph.builder import KnowledgeGraphBuilder
from src.processing.temporal.tagger import TemporalTagger

logger = get_logger(__name__)


class ProcessingPipeline:
    """End-to-end processing: SourceDocument → chunks → embeddings → graph."""

    def __init__(self, tenant_id: str):
        self.tenant_id = tenant_id
        self.chunker = SemanticChunker()
        self.entity_linker = EntityLinker(tenant_id)
        self.temporal_tagger = TemporalTagger(tenant_id)
        self.embedding_pipeline = EmbeddingPipeline(tenant_id)
        self.graph_builder = KnowledgeGraphBuilder(tenant_id)

    async def process(self, document: SourceDocument) -> list[Chunk]:
        """
        Full processing pipeline for a single document.

        Returns the processed chunks.
        """
        logger.info(
            "Processing document",
            doc_id=document.id,
            source_type=document.source_type.value,
            source_id=document.source_id,
        )

        # 1. Chunk the document
        chunks = self.chunker.chunk(document)
        logger.debug("Chunking complete", chunk_count=len(chunks))

        # 2. Entity linking — enrich chunks with cross-references
        self.entity_linker.link_chunks(chunks)

        # 3. Temporal tagging — compute staleness scores
        self.temporal_tagger.tag_chunks(chunks)

        # 4. Embed and store in Qdrant
        stored_count = await self.embedding_pipeline.embed_and_store(chunks)
        logger.debug("Embedding complete", stored=stored_count)

        # 5. Add to knowledge graph
        try:
            await self.graph_builder.ingest_document(document)
            logger.debug("Graph ingestion complete")
        except Exception as e:
            # Graph ingestion failure shouldn't block the pipeline
            logger.warning("Graph ingestion failed", error=str(e))

        logger.info(
            "Document processed",
            doc_id=document.id,
            chunks=len(chunks),
            stored=stored_count,
        )

        return chunks

    async def reprocess(self, document: SourceDocument) -> list[Chunk]:
        """
        Re-process a document (e.g., after an update).
        Deletes old chunks first, then processes fresh.
        """
        # Delete old embeddings for this document
        await self.embedding_pipeline.delete_by_document(document.id)

        # Process fresh
        return await self.process(document)

    async def process_batch(self, documents: list[SourceDocument]) -> int:
        """
        Process a batch of documents. Returns total chunks created.

        Also performs cross-document entity linking.
        """
        total_chunks = 0

        # Cross-document entity linking first
        cross_refs = self.entity_linker.link_documents(documents)

        for doc in documents:
            # Merge cross-refs into document's entity list
            if doc.id in cross_refs:
                existing = {(r.entity_type, r.entity_id) for r in doc.linked_entities}
                for ref in cross_refs[doc.id]:
                    if (ref.entity_type, ref.entity_id) not in existing:
                        doc.linked_entities.append(ref)

            try:
                chunks = await self.process(doc)
                total_chunks += len(chunks)
            except Exception as e:
                logger.error(
                    "Failed to process document",
                    doc_id=doc.id,
                    source_id=doc.source_id,
                    error=str(e),
                )
                continue

        return total_chunks
