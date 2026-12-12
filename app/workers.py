# -*- coding: utf-8 -*-
"""Background engagement rescoring (debounced via a Redis set; safe across replicas)."""
import asyncio  # Sleep and cancellation
import logging  # Operational logging
import uuid  # UUID type

from sqlmodel import select, update  # Query builders

from app.cache import Cache  # Cache facade
from app.config import ApiSettings  # Interval and weights
from app.models import FeedItem  # Feed table
from app.scoring import dwell_by_post, load_cohorts, score_post  # Scoring

logger = logging.getLogger(__name__)  # Module logger
PENDING_KEY = "rescore:pending"  # Redis set of post ids needing a new score
MAX_OWNERS_PER_POST = 2000  # Bound work per cycle


async def rescore_post(sessionmaker, cache: Cache, api: ApiSettings, post_id: uuid.UUID) -> None:  # Recompute scores for one post
    async with sessionmaker() as session:  # Dedicated session
        dwell = (await dwell_by_post(session, [post_id])).get(post_id, {})  # Aggregated interaction time
        owners = (await session.exec(select(FeedItem.owner_id).where(FeedItem.feed_object == post_id).limit(MAX_OWNERS_PER_POST))).all()  # Feeds containing the post
        updates = []  # Bulk update payload
        for owner in owners:  # Score per viewer
            cohorts = await load_cohorts(session, cache, owner)  # Viewer cohorts (cached)
            updates.append({"owner_id": owner, "feed_object": post_id, "engagement_rating_score": score_post(owner, dwell, cohorts, api)})  # New score
        if updates:  # Anything to write
            await session.exec(update(FeedItem), params=updates)  # ORM bulk UPDATE by primary key
            await session.commit()  # Save


async def rescore_loop(app) -> None:  # Long-running task started in lifespan
    while True:  # Until cancelled
        try:  # Keep the loop alive on errors
            await asyncio.sleep(app.state.api_settings.rescore_interval_seconds)  # Debounce interval
            raw_ids = await app.state.cache.redis.spop(PENDING_KEY, 50)  # Atomically claim up to 50 posts
            for raw in raw_ids or []:  # Process each
                await rescore_post(app.state.sessionmaker, app.state.cache, app.state.api_settings, uuid.UUID(raw))  # Recompute
        except asyncio.CancelledError:  # Shutdown requested
            raise  # Propagate
        except Exception:  # Anything else: log and continue
            logger.exception("rescore cycle failed")  # Diagnostics
