# -*- coding: utf-8 -*-
"""Feed fan-out (write path for normal users, read path for popular authors) and feed assembly."""
import logging  # Operational logging
import uuid  # UUID type
from datetime import datetime, timedelta  # Window maths

from sqlalchemy import delete, func, tuple_  # SQL helpers
from sqlalchemy.dialects.postgresql import insert as pg_insert  # INSERT .. ON CONFLICT
from sqlalchemy.ext.asyncio import async_sessionmaker  # Session factory type
from sqlmodel import select  # Query builder
from sqlmodel.ext.asyncio.session import AsyncSession  # Async session

from app.cache import Cache  # Cache facade
from app.config import ApiSettings  # Feed settings
from app.models import FeedItem, Friend, FriendStatus, Post, User, utcnow  # Tables
from app.schemas import FeedEntry  # Response model
from app.scoring import dwell_by_post, load_cohorts, score_post  # Engagement scoring

logger = logging.getLogger(__name__)  # Module logger


async def trim_feeds(session: AsyncSession, owner_ids: list[uuid.UUID], cap: int, cutoff: datetime) -> None:  # Enforce 48h window and 250 cap
    await session.exec(  # Drop posts older than the window
        delete(FeedItem).where(FeedItem.owner_id.in_(owner_ids), FeedItem.feed_object.in_(select(Post.post_id).where(Post.created_at < cutoff))).execution_options(synchronize_session=False)
    )
    ranked = (  # Rank each owner's rows from newest to oldest
        select(FeedItem.owner_id.label("o"), FeedItem.feed_object.label("p"), func.row_number().over(partition_by=FeedItem.owner_id, order_by=Post.created_at.desc()).label("rn"))
        .join(Post, Post.post_id == FeedItem.feed_object).where(FeedItem.owner_id.in_(owner_ids)).subquery()
    )
    overflow = select(ranked.c.o, ranked.c.p).where(ranked.c.rn > cap)  # Rows beyond the cap (the oldest ones)
    await session.exec(delete(FeedItem).where(tuple_(FeedItem.owner_id, FeedItem.feed_object).in_(overflow)).execution_options(synchronize_session=False))  # Replace old with new


async def fan_out_post(sessionmaker: async_sessionmaker, post_id: uuid.UUID, author_id: uuid.UUID, api: ApiSettings) -> None:  # Push a new post into friends' feeds
    cutoff = utcnow() - timedelta(hours=api.feed_window_hours)  # Window start
    try:  # Background task: never raise into the server
        async with sessionmaker() as session:  # Dedicated session
            friend_count = (await session.exec(select(User.friend_count).where(User.user_id == author_id))).first()  # Popularity check
            if friend_count is None or friend_count >= api.popular_friend_threshold:  # Popular author
                logger.info("post %s: popular author, fan-out deferred to read time", post_id)  # Pull model
                return  # Nothing to push
            last, total = None, 0  # Keyset cursor and counter
            while True:  # Batch through followers
                stmt = select(Friend.friend_id).where(Friend.user_id == author_id, Friend.status == FriendStatus.accepted).order_by(Friend.friend_id).limit(api.fanout_batch_size)  # Next batch
                if last is not None:  # Continue after the previous batch
                    stmt = stmt.where(Friend.friend_id > last)  # Keyset condition
                follower_ids = (await session.exec(stmt)).all()  # Follower ids
                if not follower_ids:  # No more followers
                    break  # Done
                rows = [{"owner_id": f, "feed_object": post_id, "engagement_rating_score": 0.0, "seen": False} for f in follower_ids]  # Feed rows
                await session.exec(pg_insert(FeedItem).values(rows).on_conflict_do_nothing())  # Idempotent insert
                await trim_feeds(session, follower_ids, api.feed_max_items, cutoff)  # Keep feeds bounded
                await session.commit()  # One transaction per batch
                last, total = follower_ids[-1], total + len(follower_ids)  # Advance
            logger.info("post %s fanned out to %d feeds", post_id, total)  # Summary
    except Exception:  # Log and swallow
        logger.exception("fan-out failed for post %s", post_id)  # Diagnostics


async def build_feed(session: AsyncSession, cache: Cache, viewer_id: uuid.UUID, api: ApiSettings) -> list[FeedEntry]:  # Assemble the viewer's feed
    cutoff = utcnow() - timedelta(hours=api.feed_window_hours)  # Only the last 48h (configurable)
    pushed = (await session.exec(  # Rows materialised by fan-out on write
        select(FeedItem, Post, User.username).join(Post, Post.post_id == FeedItem.feed_object).join(User, User.user_id == Post.author_id)
        .where(FeedItem.owner_id == viewer_id, Post.created_at >= cutoff, Post.deleted.is_(False))
    )).all()  # (feed row, post, author name)
    entries = {  # Keyed by post id to avoid duplicates
        post.post_id: FeedEntry(post_id=post.post_id, author_id=post.author_id, author_username=name, content=post.content, created_at=post.created_at, score=item.engagement_rating_score, seen=item.seen)
        for item, post, name in pushed
    }

    async def popular_loader() -> list[str]:  # Cache-miss query for popular friends
        ids = (await session.exec(  # Friends whose friend_count passes the threshold
            select(Friend.friend_id).join(User, User.user_id == Friend.friend_id).where(Friend.user_id == viewer_id, Friend.status == FriendStatus.accepted, User.friend_count >= api.popular_friend_threshold)
        )).all()  # Popular friend ids
        return [str(i) for i in ids]  # JSON-able

    popular_ids = [uuid.UUID(i) for i in await cache.cached(f"popular:{viewer_id}", cache.settings.cohort_ttl_seconds, popular_loader)]  # Cached lookup
    if popular_ids:  # Fan-out on read for popular authors
        pulled = (await session.exec(  # Their recent posts not already in the feed
            select(Post, User.username).join(User, User.user_id == Post.author_id)
            .where(Post.author_id.in_(popular_ids), Post.created_at >= cutoff, Post.deleted.is_(False), Post.post_id.not_in(list(entries)))
            .order_by(Post.created_at.desc()).limit(api.feed_max_items)
        )).all()  # (post, author name)
        if pulled:  # Score and merge them
            cohorts = await load_cohorts(session, cache, viewer_id)  # Viewer's cohorts
            dwell = await dwell_by_post(session, [p.post_id for p, _ in pulled])  # Interaction time per post
            rows = []  # Rows to persist into the existing feed
            for post, name in pulled:  # Build entries
                score = score_post(viewer_id, dwell.get(post.post_id, {}), cohorts, api)  # Engagement score
                entries[post.post_id] = FeedEntry(post_id=post.post_id, author_id=post.author_id, author_username=name, content=post.content, created_at=post.created_at, score=score, seen=False)  # Merge
                rows.append({"owner_id": viewer_id, "feed_object": post.post_id, "engagement_rating_score": score, "seen": False})  # Persist row
            await session.exec(pg_insert(FeedItem).values(rows).on_conflict_do_nothing())  # Add to the existing feed
            await trim_feeds(session, [viewer_id], api.feed_max_items, cutoff)  # Respect the cap
            await session.commit()  # Save
    ordered = sorted(entries.values(), key=lambda e: (-e.score, -e.created_at.timestamp()))  # Engagement first, then newest
    return ordered[: api.feed_max_items]  # Never exceed the cap
