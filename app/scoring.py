# -*- coding: utf-8 -*-
"""Engagement scoring.

Score(viewer, post) = sum_i weight_i * log1p(seconds_i), where seconds_i is the aggregated
interaction time on the post by cohort i of the viewer, in priority order:
  1. friends          - the viewer's accepted friends
  2. correlated users - users who interacted with the same posts as the viewer (last 7 days)
  3. nearby users     - friends-of-friends (graph proximity; there is no geo data in the schema)
  4. wide base        - everyone else
"""
import math  # log1p dampening
import uuid  # UUID type
from collections import defaultdict  # Group rows
from dataclasses import dataclass  # Cohort container
from datetime import timedelta  # Lookback window

from sqlalchemy import func  # SQL aggregates
from sqlalchemy.orm import aliased  # Self-joins
from sqlmodel import select  # Query builder
from sqlmodel.ext.asyncio.session import AsyncSession  # Async session

from app.cache import Cache  # Cohort cache
from app.config import ApiSettings  # Weights
from app.models import Friend, FriendStatus, Interaction, utcnow  # Tables

CORRELATED_LIMIT = 50  # Closest behavioural neighbours kept
NEARBY_LIMIT = 2000  # Friends-of-friends kept
LOOKBACK_DAYS = 7  # Window for behavioural similarity


@dataclass(frozen=True)  # Immutable cohort sets
class Cohorts:  # Viewer-specific groups of users
    friends: frozenset[uuid.UUID]  # Tier 1
    correlated: frozenset[uuid.UUID]  # Tier 2
    nearby: frozenset[uuid.UUID]  # Tier 3


async def load_cohorts(session: AsyncSession, cache: Cache, viewer_id: uuid.UUID) -> Cohorts:  # Cached cohort lookup
    async def loader() -> dict:  # Cache-miss computation
        friends = (await session.exec(select(Friend.friend_id).where(Friend.user_id == viewer_id, Friend.status == FriendStatus.accepted))).all()  # Tier 1
        f1, f2 = aliased(Friend), aliased(Friend)  # Two hops through the graph
        fof = (await session.exec(  # Tier 3 query
            select(f2.friend_id).where(f1.user_id == viewer_id, f1.status == FriendStatus.accepted, f2.user_id == f1.friend_id, f2.status == FriendStatus.accepted, f2.friend_id != viewer_id).distinct().limit(NEARBY_LIMIT)
        )).all()  # Friends-of-friends
        i1, i2 = aliased(Interaction), aliased(Interaction)  # Co-interaction self-join
        since = utcnow() - timedelta(days=LOOKBACK_DAYS)  # Lookback start
        correlated = (await session.exec(  # Tier 2 query
            select(i2.user_id).where(i1.user_id == viewer_id, i1.created_at >= since, i2.post_id == i1.post_id, i2.user_id != viewer_id)
            .group_by(i2.user_id).order_by(func.count(func.distinct(i2.post_id)).desc()).limit(CORRELATED_LIMIT)
        )).all()  # Most overlapping users first
        near = set(fof) - set(friends)  # A friend is tier 1, not tier 3
        return {"friends": [str(u) for u in friends], "correlated": [str(u) for u in correlated], "nearby": [str(u) for u in near]}  # JSON-able

    data = await cache.cached(f"cohorts:{viewer_id}", cache.settings.cohort_ttl_seconds, loader)  # Read-through
    return Cohorts(*(frozenset(uuid.UUID(u) for u in data[k]) for k in ("friends", "correlated", "nearby")))  # Rebuild UUID sets


async def dwell_by_post(session: AsyncSession, post_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[uuid.UUID, float]]:  # post -> user -> seconds
    if not post_ids:  # Nothing to aggregate
        return {}  # Empty result
    rows = (await session.exec(  # One aggregate query for all posts
        select(Interaction.post_id, Interaction.user_id, func.sum(Interaction.seconds)).where(Interaction.post_id.in_(post_ids)).group_by(Interaction.post_id, Interaction.user_id)
    )).all()  # Rows of (post, user, seconds)
    result: dict[uuid.UUID, dict[uuid.UUID, float]] = defaultdict(dict)  # Nested mapping
    for post_id, user_id, seconds in rows:  # Fill the mapping
        result[post_id][user_id] = float(seconds)  # Total dwell time
    return result  # Aggregated dwell


def score_post(viewer_id: uuid.UUID, dwell: dict[uuid.UUID, float], cohorts: Cohorts, api: ApiSettings) -> float:  # Pure scoring function
    totals = [0.0, 0.0, 0.0, 0.0]  # friends, correlated, nearby, wide
    for user_id, seconds in dwell.items():  # Bucket each user's time
        if user_id == viewer_id:  # The viewer's own time doesn't count
            continue  # Skip
        if user_id in cohorts.friends:  # Tier 1
            totals[0] += seconds  # Friends bucket
        elif user_id in cohorts.correlated:  # Tier 2
            totals[1] += seconds  # Correlated bucket
        elif user_id in cohorts.nearby:  # Tier 3
            totals[2] += seconds  # Nearby bucket
        else:  # Tier 4
            totals[3] += seconds  # Wide bucket
    weights = (api.weight_friends, api.weight_correlated, api.weight_nearby, api.weight_wide)  # Priority-ordered weights
    return sum(w * math.log1p(t) for w, t in zip(weights, totals))  # Diminishing returns per tier
