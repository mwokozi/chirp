# -*- coding: utf-8 -*-
"""Personalised feed endpoint."""
from fastapi import APIRouter, Depends, Query, Request  # FastAPI primitives
from sqlalchemy import update  # SQL helper
from sqlmodel.ext.asyncio.session import AsyncSession  # Async session

from app.cache import Cache  # Cache facade
from app.config import get_api_settings  # Feed settings
from app.deps import CurrentUser, get_cache, get_current_user, get_session  # Dependencies
from app.feed_service import build_feed  # Feed assembly
from app.models import FeedItem  # Feed table
from app.schemas import FeedEntry  # Response model

router = APIRouter(tags=["feed"])  # Route group


@router.get("/feed", response_model=list[FeedEntry])  # Ranked feed (engagement, then recency)
async def read_feed(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0), me: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session), cache: Cache = Depends(get_cache)):
    key = f"feed:{me.user_id}:{limit}:{offset}"  # Page-specific cache key
    hit = await cache.get_json(key)  # Short-TTL cache
    if hit is not None:  # Serve cached page
        return hit  # Cached JSON
    entries = await build_feed(session, cache, me.user_id, get_api_settings())  # Merge pushed + pulled rows, rank
    page = entries[offset: offset + limit]  # Requested slice
    payload = [e.model_dump(mode="json") for e in page]  # JSON-able page
    unseen = [e.post_id for e in page if not e.seen]  # Rows to flag
    if unseen:  # Mark returned rows as seen
        await session.exec(update(FeedItem).where(FeedItem.owner_id == me.user_id, FeedItem.feed_object.in_(unseen)).values(seen=True).execution_options(synchronize_session=False))  # Bulk flag
        await session.commit()  # Persist
    await cache.set_json(key, payload, cache.settings.feed_ttl_seconds)  # Cache with short TTL
    return payload  # Response
