"""
Abstract base for all data source ingesters.

Every ingester must implement:
  - bulk_ingest(): one-time historical import
  - handle_webhook(): real-time event processing
  - normalize(): convert source-specific data to SourceDocument
"""

from __future__ import annotations

import abc
from typing import Any, AsyncIterator

from src.core.logging import get_logger
from src.core.models import IngestionEvent, SourceDocument, SourceType

logger = get_logger(__name__)


class BaseIngester(abc.ABC):
    """Abstract base class for all data source ingesters."""

    def __init__(self, tenant_id: str, source_type: SourceType):
        self.tenant_id = tenant_id
        self.source_type = source_type
        self.logger = get_logger(f"ingester.{source_type.value}")

    @abc.abstractmethod
    async def bulk_ingest(self, **kwargs: Any) -> AsyncIterator[SourceDocument]:
        """
        Perform a full historical import from the data source.
        Yields SourceDocuments as they are fetched and normalized.
        """
        ...

    @abc.abstractmethod
    async def handle_webhook(self, payload: dict[str, Any]) -> list[IngestionEvent]:
        """
        Process a real-time webhook event from the source.
        Returns a list of IngestionEvents to be published to the queue.
        """
        ...

    @abc.abstractmethod
    async def normalize(self, raw_data: dict[str, Any]) -> SourceDocument:
        """
        Convert source-specific data into a normalized SourceDocument.
        """
        ...

    @abc.abstractmethod
    async def verify_webhook(self, headers: dict[str, str], body: bytes) -> bool:
        """
        Verify webhook signature for security.
        """
        ...

    async def test_connection(self) -> bool:
        """
        Test that the connection to the data source works.
        Override in subclasses with source-specific health checks.
        """
        return True
