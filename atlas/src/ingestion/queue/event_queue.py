"""
Event Queue — Redis Streams based event bus.

Decouples ingestion from processing. When an ingester produces a SourceDocument,
it publishes an IngestionEvent to a Redis Stream. Processing workers consume
from the stream, chunk, embed, and store.

Why Redis Streams over Kafka for MVP:
  - Zero operational overhead (you already need Redis for caching)
  - Consumer groups give you exactly-once-ish processing
  - Trivial to swap for Kafka later (same producer/consumer interface)
"""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

import redis.asyncio as redis

from src.core.config import get_settings
from src.core.database import get_redis
from src.core.logging import get_logger
from src.core.models import IngestionEvent

logger = get_logger(__name__)

# Stream names per tenant follow the pattern: atlas:{tenant_id}:events
STREAM_KEY_TEMPLATE = "atlas:{tenant_id}:events"
CONSUMER_GROUP = "atlas-processors"
DEAD_LETTER_SUFFIX = ":dead-letter"


class EventProducer:
    """Publishes IngestionEvents to a Redis Stream."""

    def __init__(self, tenant_id: str):
        self.tenant_id = tenant_id
        self.stream_key = STREAM_KEY_TEMPLATE.format(tenant_id=tenant_id)
        self._redis: redis.Redis | None = None

    async def _get_redis(self) -> redis.Redis:
        if self._redis is None:
            self._redis = await get_redis()
        return self._redis

    async def publish(self, event: IngestionEvent) -> str:
        """
        Publish an event to the stream.

        Returns the Redis stream message ID.
        """
        r = await self._get_redis()
        settings = get_settings()

        # Serialize — store document as nested JSON string
        event_data = event.model_dump(mode="json")
        payload = {
            "event_id": event.event_id,
            "event_type": event.event_type,
            "source_type": event.source_type.value,
            "source_id": event.source_id,
            "tenant_id": event.tenant_id,
            "timestamp": event.timestamp.isoformat(),
            "data": json.dumps(event_data),
        }

        message_id = await r.xadd(
            self.stream_key,
            payload,
            maxlen=settings.redis_stream_max_len,
            approximate=True,
        )

        logger.debug(
            "Event published",
            stream=self.stream_key,
            event_type=event.event_type,
            source_id=event.source_id,
            message_id=message_id,
        )

        return message_id

    async def publish_batch(self, events: list[IngestionEvent]) -> list[str]:
        """Publish multiple events. Returns list of message IDs."""
        r = await self._get_redis()
        settings = get_settings()
        message_ids = []

        async with r.pipeline(transaction=False) as pipe:
            for event in events:
                event_data = event.model_dump(mode="json")
                payload = {
                    "event_id": event.event_id,
                    "event_type": event.event_type,
                    "source_type": event.source_type.value,
                    "source_id": event.source_id,
                    "tenant_id": event.tenant_id,
                    "timestamp": event.timestamp.isoformat(),
                    "data": json.dumps(event_data),
                }
                pipe.xadd(
                    self.stream_key,
                    payload,
                    maxlen=settings.redis_stream_max_len,
                    approximate=True,
                )

            results = await pipe.execute()
            message_ids = [str(r) for r in results]

        logger.info(
            "Batch published",
            stream=self.stream_key,
            count=len(events),
        )

        return message_ids


class EventConsumer:
    """
    Consumes IngestionEvents from a Redis Stream using consumer groups.

    Consumer groups give us:
      - Multiple workers processing in parallel
      - At-least-once delivery
      - Automatic re-delivery of failed messages (pending entries list)
    """

    def __init__(
        self,
        tenant_id: str,
        consumer_name: str,
        group: str = CONSUMER_GROUP,
        batch_size: int = 10,
        block_ms: int = 5000,
    ):
        self.tenant_id = tenant_id
        self.consumer_name = consumer_name
        self.group = group
        self.batch_size = batch_size
        self.block_ms = block_ms
        self.stream_key = STREAM_KEY_TEMPLATE.format(tenant_id=tenant_id)
        self._redis: redis.Redis | None = None
        self._initialized = False

    async def _get_redis(self) -> redis.Redis:
        if self._redis is None:
            self._redis = await get_redis()
        return self._redis

    async def _ensure_group(self) -> None:
        """Create consumer group if it doesn't exist."""
        if self._initialized:
            return

        r = await self._get_redis()
        try:
            await r.xgroup_create(
                self.stream_key,
                self.group,
                id="0",
                mkstream=True,
            )
            logger.info(
                "Consumer group created",
                stream=self.stream_key,
                group=self.group,
            )
        except redis.ResponseError as e:
            if "BUSYGROUP" not in str(e):
                raise
            # Group already exists — that's fine
        self._initialized = True

    async def consume(self) -> AsyncIterator[tuple[str, IngestionEvent]]:
        """
        Consume events from the stream. Yields (message_id, event) tuples.

        After processing, call ack(message_id) to acknowledge.
        Unacknowledged messages will be re-delivered after a timeout.
        """
        await self._ensure_group()
        r = await self._get_redis()

        # First: process any pending (previously claimed but not acked) messages
        async for msg_id, event in self._process_pending(r):
            yield msg_id, event

        # Then: read new messages
        while True:
            results = await r.xreadgroup(
                groupname=self.group,
                consumername=self.consumer_name,
                streams={self.stream_key: ">"},
                count=self.batch_size,
                block=self.block_ms,
            )

            if not results:
                continue

            for _stream, messages in results:
                for message_id, fields in messages:
                    try:
                        event = self._deserialize(fields)
                        yield message_id, event
                    except Exception as e:
                        logger.error(
                            "Failed to deserialize event",
                            message_id=message_id,
                            error=str(e),
                        )
                        # Move to dead letter
                        await self._dead_letter(r, message_id, fields, str(e))
                        await self.ack(message_id)

    async def _process_pending(
        self, r: redis.Redis
    ) -> AsyncIterator[tuple[str, IngestionEvent]]:
        """Process messages that were claimed but not acknowledged (crashed workers)."""
        while True:
            pending = await r.xpending_range(
                self.stream_key,
                self.group,
                min="-",
                max="+",
                count=self.batch_size,
                consumername=self.consumer_name,
            )

            if not pending:
                break

            msg_ids = [p["message_id"] for p in pending]
            claimed = await r.xclaim(
                self.stream_key,
                self.group,
                self.consumer_name,
                min_idle_time=30_000,  # 30 seconds
                message_ids=msg_ids,
            )

            for message_id, fields in claimed:
                try:
                    event = self._deserialize(fields)
                    yield message_id, event
                except Exception as e:
                    logger.error(
                        "Failed to deserialize pending event",
                        message_id=message_id,
                        error=str(e),
                    )
                    await self._dead_letter(r, message_id, fields, str(e))
                    await self.ack(message_id)

    async def ack(self, message_id: str) -> None:
        """Acknowledge a processed message."""
        r = await self._get_redis()
        await r.xack(self.stream_key, self.group, message_id)

    async def _dead_letter(
        self,
        r: redis.Redis,
        message_id: str,
        fields: dict[str, Any],
        error: str,
    ) -> None:
        """Move a failed message to the dead letter stream."""
        dl_key = self.stream_key + DEAD_LETTER_SUFFIX
        fields_copy = dict(fields)
        fields_copy["_error"] = error
        fields_copy["_original_id"] = str(message_id)
        await r.xadd(dl_key, fields_copy, maxlen=10_000, approximate=True)
        logger.warning("Event moved to dead letter", message_id=message_id, error=error)

    @staticmethod
    def _deserialize(fields: dict[str, Any]) -> IngestionEvent:
        """Deserialize a Redis stream message into an IngestionEvent."""
        data_str = fields.get("data", "{}")
        if isinstance(data_str, bytes):
            data_str = data_str.decode("utf-8")
        event_data = json.loads(data_str)
        return IngestionEvent.model_validate(event_data)


class EventQueueManager:
    """High-level manager for queue operations (health checks, metrics, cleanup)."""

    @staticmethod
    async def get_stream_info(tenant_id: str) -> dict[str, Any]:
        """Get stream length and consumer group info."""
        r = await get_redis()
        stream_key = STREAM_KEY_TEMPLATE.format(tenant_id=tenant_id)

        try:
            info = await r.xinfo_stream(stream_key)
            groups = await r.xinfo_groups(stream_key)
            return {
                "length": info.get("length", 0),
                "first_entry": info.get("first-entry"),
                "last_entry": info.get("last-entry"),
                "groups": [
                    {
                        "name": g.get("name"),
                        "consumers": g.get("consumers"),
                        "pending": g.get("pending"),
                        "last_delivered_id": g.get("last-delivered-id"),
                    }
                    for g in groups
                ],
            }
        except redis.ResponseError:
            return {"length": 0, "groups": []}

    @staticmethod
    async def trim_stream(tenant_id: str, max_len: int = 100_000) -> int:
        """Trim a stream to max_len entries. Returns number of trimmed entries."""
        r = await get_redis()
        stream_key = STREAM_KEY_TEMPLATE.format(tenant_id=tenant_id)
        return await r.xtrim(stream_key, maxlen=max_len, approximate=True)
