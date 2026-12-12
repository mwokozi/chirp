# -*- coding: utf-8 -*-
"""RedisBloom filter of taken usernames.

BF.EXISTS == 0 means the username is *definitely* free, so /register can skip the DB read.
Persistence relies on Redis AOF with appendfsync=always (see docker-compose.yml).
"""
import logging  # Operational logging

from redis.asyncio import Redis  # Async Redis client
from redis.exceptions import RedisError, ResponseError  # Redis errors
from sqlalchemy.ext.asyncio import async_sessionmaker  # Session factory type
from sqlmodel import select  # Query builder

from app.config import CacheSettings  # Bloom parameters
from app.models import User  # Source of truth for usernames

logger = logging.getLogger(__name__)  # Module logger


async def ensure_filter(redis: Redis, settings: CacheSettings, sessionmaker: async_sessionmaker) -> None:  # Create + backfill on first start
    try:  # Attempt creation
        await redis.execute_command("BF.RESERVE", settings.bloom_key, settings.bloom_error_rate, settings.bloom_capacity)  # New empty filter
    except ResponseError as exc:  # Already exists?
        if "item exists" in str(exc).lower():  # Persisted from an earlier run
            logger.info("bloom filter already present")  # Nothing to backfill
            return  # Done
        raise  # Unexpected Redis error
    logger.info("bloom filter created; backfilling usernames")  # Fresh filter needs existing users
    last = ""  # Keyset pagination cursor
    async with sessionmaker() as session:  # One session for the backfill
        while True:  # Page through usernames
            names = (await session.exec(select(User.username).where(User.username > last).order_by(User.username).limit(1000))).all()  # Next page
            if not names:  # No more rows
                break  # Finished
            await redis.execute_command("BF.MADD", settings.bloom_key, *names)  # Bulk add
            last = names[-1]  # Advance cursor


async def might_exist(redis: Redis, key: str, username: str) -> bool:  # False => definitely available
    try:  # Redis may be down
        return bool(await redis.execute_command("BF.EXISTS", key, username))  # 0/1 reply
    except RedisError:  # Fail open to the database check
        logger.warning("bloom lookup failed; falling back to DB")  # Record the failure
        return True  # Treat as "maybe taken"


async def add(redis: Redis, key: str, username: str) -> None:  # Record a username
    try:  # Redis may be down
        await redis.execute_command("BF.ADD", key, username)  # Insert into the filter
    except RedisError:  # DB unique constraint remains the safety net
        logger.warning("bloom add failed for a new username")  # Record the failure
