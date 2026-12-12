# -*- coding: utf-8 -*-
"""Thin JSON cache over Redis. Cache failures never break requests."""
import json  # (De)serialise cached values
import logging  # Warn on cache trouble
from typing import Any, Awaitable, Callable  # Typing helpers

from redis.asyncio import Redis  # Async Redis client
from redis.exceptions import RedisError  # Base Redis error

from app.config import CacheSettings  # TTLs and bloom settings

logger = logging.getLogger(__name__)  # Module logger


class Cache:  # Cache facade stored on app.state
    def __init__(self, redis: Redis, settings: CacheSettings) -> None:  # Wire dependencies
        self.redis = redis  # Raw client (bloom, sets, ping)
        self.settings = settings  # TTL configuration

    async def get_json(self, key: str) -> Any | None:  # Read a cached value
        try:  # Redis may be down
            raw = await self.redis.get(key)  # Fetch string
        except RedisError:  # Degrade gracefully
            logger.warning("cache get failed for %s", key)  # Record the failure
            return None  # Behave like a miss
        return json.loads(raw) if raw is not None else None  # Decode or miss

    async def set_json(self, key: str, value: Any, ttl: int | None = None) -> None:  # Write a value with TTL
        try:  # Redis may be down
            await self.redis.set(key, json.dumps(value, ensure_ascii=False), ex=ttl or self.settings.default_ttl_seconds)  # SET with expiry
        except RedisError:  # Degrade gracefully
            logger.warning("cache set failed for %s", key)  # Record the failure

    async def delete(self, *keys: str) -> None:  # Invalidate keys
        if not keys:  # Nothing to do
            return  # Early exit
        try:  # Redis may be down
            await self.redis.delete(*keys)  # Remove keys
        except RedisError:  # Degrade gracefully
            logger.warning("cache delete failed for %s", keys)  # Record the failure

    async def cached(self, key: str, ttl: int, loader: Callable[[], Awaitable[Any]]) -> Any:  # Read-through helper
        hit = await self.get_json(key)  # Try the cache first
        if hit is not None:  # Cache hit (empty lists count)
            return hit  # Serve cached value
        value = await loader()  # Miss: run the expensive query
        if value is not None:  # Never cache "not found"
            await self.set_json(key, value, ttl)  # Store for next time
        return value  # Return fresh value
