"""
Database connection management.

Provides async SQLAlchemy engine + session factory for PostgreSQL,
Redis client, Qdrant client, and Neo4j driver.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncGenerator

import redis.asyncio as redis
from neo4j import AsyncGraphDatabase, AsyncDriver
from qdrant_client import AsyncQdrantClient
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.core.config import get_settings
from src.core.logging import get_logger

logger = get_logger(__name__)

# ── Module-level singletons (initialized on first use) ───────────────────────

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_redis_client: redis.Redis | None = None
_qdrant_client: AsyncQdrantClient | None = None
_neo4j_driver: AsyncDriver | None = None


# ── PostgreSQL ───────────────────────────────────────────────────────────────


def get_engine() -> AsyncEngine:
    """Get or create the async SQLAlchemy engine."""
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = create_async_engine(
            settings.postgres_url,
            echo=settings.debug,
            pool_size=20,
            max_overflow=10,
            pool_pre_ping=True,
            pool_recycle=3600,
        )
        logger.info("PostgreSQL engine created", host=settings.postgres_host)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Get or create the async session factory."""
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _session_factory


@asynccontextmanager
async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """Provide a transactional database session."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


# ── Redis ────────────────────────────────────────────────────────────────────


async def get_redis() -> redis.Redis:
    """Get or create the Redis client."""
    global _redis_client
    if _redis_client is None:
        settings = get_settings()
        _redis_client = redis.from_url(
            settings.redis_url,
            decode_responses=True,
            max_connections=50,
        )
        logger.info("Redis client created", url=settings.redis_url)
    return _redis_client


# ── Qdrant ───────────────────────────────────────────────────────────────────


async def get_qdrant() -> AsyncQdrantClient:
    """Get or create the Qdrant client."""
    global _qdrant_client
    if _qdrant_client is None:
        settings = get_settings()
        api_key = (
            settings.qdrant_api_key.get_secret_value()
            if settings.qdrant_api_key
            else None
        )
        _qdrant_client = AsyncQdrantClient(
            host=settings.qdrant_host,
            port=settings.qdrant_port,
            api_key=api_key,
        )
        logger.info("Qdrant client created", host=settings.qdrant_host)
    return _qdrant_client


# ── Neo4j ────────────────────────────────────────────────────────────────────


async def get_neo4j() -> AsyncDriver:
    """Get or create the Neo4j driver."""
    global _neo4j_driver
    if _neo4j_driver is None:
        settings = get_settings()
        _neo4j_driver = AsyncGraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_user, settings.neo4j_password.get_secret_value()),
        )
        logger.info("Neo4j driver created", uri=settings.neo4j_uri)
    return _neo4j_driver


# ── Cleanup ──────────────────────────────────────────────────────────────────


async def close_all_connections() -> None:
    """Gracefully close all database connections."""
    global _engine, _redis_client, _qdrant_client, _neo4j_driver

    if _engine is not None:
        await _engine.dispose()
        _engine = None
        logger.info("PostgreSQL engine closed")

    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None
        logger.info("Redis client closed")

    if _qdrant_client is not None:
        await _qdrant_client.close()
        _qdrant_client = None
        logger.info("Qdrant client closed")

    if _neo4j_driver is not None:
        await _neo4j_driver.close()
        _neo4j_driver = None
        logger.info("Neo4j driver closed")
