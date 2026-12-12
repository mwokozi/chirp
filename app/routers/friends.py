# -*- coding: utf-8 -*-
"""Friends list, friend requests and responding to a request."""
from fastapi import APIRouter, Depends, HTTPException, Request, status  # FastAPI primitives
from sqlalchemy import and_, or_, update  # SQL helpers
from sqlalchemy.dialects.postgresql import insert as pg_insert  # INSERT .. ON CONFLICT
from sqlmodel import select  # Query builder
from sqlmodel.ext.asyncio.session import AsyncSession  # Async session

from app.cache import Cache  # Cache facade
from app.deps import CurrentUser, get_cache, get_current_user, get_session  # Dependencies
from app.models import Friend, FriendStatus, User  # Tables
from app.schemas import FriendOut, FriendRequestIn, FriendRequestOut, RequestActionIn  # Schemas

router = APIRouter(tags=["friends"])  # Route group


@router.get("/friends", response_model=list[FriendOut])  # Accepted friends
async def list_friends(me: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session), cache: Cache = Depends(get_cache)):
    async def load() -> list[dict]:  # Cache-miss query
        rows = (await session.exec(  # Friends with usernames
            select(User.username, Friend.created_at).join(User, User.user_id == Friend.friend_id).where(Friend.user_id == me.user_id, Friend.status == FriendStatus.accepted).order_by(User.username)
        )).all()  # (username, since)
        return [{"username": u, "since": s.isoformat()} for u, s in rows]  # JSON-able
    return await cache.cached(f"friends:{me.user_id}", cache.settings.friends_ttl_seconds, load)  # Read-through


@router.get("/friendrequest", response_model=list[FriendRequestOut])  # Incoming pending requests
async def incoming_requests(me: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session)):
    rows = (await session.exec(  # Pending rows addressed to me
        select(User.username, Friend.created_at).join(User, User.user_id == Friend.user_id).where(Friend.friend_id == me.user_id, Friend.status == FriendStatus.pending).order_by(Friend.created_at)
    )).all()  # (sender, created_at)
    return [FriendRequestOut(username=u, created_at=c) for u, c in rows]  # Serialise


@router.post("/friendrequest", status_code=status.HTTP_201_CREATED)  # Send a request
async def send_request(body: FriendRequestIn, me: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session)) -> dict:
    target = (await session.exec(select(User.user_id).where(User.username == body.username, User.is_active.is_(True)))).first()  # Resolve target
    if target is None:  # Unknown user
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")  # 404
    if target == me.user_id:  # Self request
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot befriend yourself")  # 400
    existing = (await session.exec(select(Friend).where(or_(and_(Friend.user_id == me.user_id, Friend.friend_id == target), and_(Friend.user_id == target, Friend.friend_id == me.user_id))))).all()  # Edges in either direction
    for edge in existing:  # Inspect each
        if edge.status in (FriendStatus.accepted, FriendStatus.pending):  # Already friends or pending
            raise HTTPException(status.HTTP_409_CONFLICT, "Friendship or request already exists")  # 409
        if edge.user_id == me.user_id:  # My earlier request was declined
            raise HTTPException(status.HTTP_409_CONFLICT, "Your previous request was declined")  # 409
    session.add(Friend(user_id=me.user_id, friend_id=target))  # New pending edge
    await session.commit()  # Persist
    return {"detail": "request sent"}  # Confirmation


@router.put("/request/{user_name}")  # Accept or decline a request received from user_name
async def respond_to_request(user_name: str, body: RequestActionIn, me: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session), cache: Cache = Depends(get_cache)) -> dict:
    requester = (await session.exec(select(User.user_id).where(User.username == user_name.strip().lower()))).first()  # Resolve sender
    if requester is None:  # Unknown user
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Request not found")  # 404
    new_status = FriendStatus.accepted if body.action == "accept" else FriendStatus.declined  # Target state
    claimed = (await session.exec(  # Atomically claim the pending request (prevents double-accept races)
        update(Friend).where(Friend.user_id == requester, Friend.friend_id == me.user_id, Friend.status == FriendStatus.pending).values(status=new_status).returning(Friend.user_id).execution_options(synchronize_session=False)
    )).first()  # One row or none
    if claimed is None:  # Nothing pending
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Request not found")  # 404
    if new_status == FriendStatus.accepted:  # Friendship is symmetric
        await session.exec(pg_insert(Friend).values(user_id=me.user_id, friend_id=requester, status=FriendStatus.accepted).on_conflict_do_update(index_elements=["user_id", "friend_id"], set_={"status": FriendStatus.accepted}))  # Reverse edge
        await session.exec(update(User).where(User.user_id.in_([me.user_id, requester])).values(friend_count=User.friend_count + 1).execution_options(synchronize_session=False))  # Maintain the popularity counter
    await session.commit()  # Persist atomically
    await cache.delete(f"friends:{me.user_id}", f"friends:{requester}", f"popular:{me.user_id}", f"popular:{requester}", f"cohorts:{me.user_id}", f"cohorts:{requester}")  # Invalidate derived data
    return {"detail": new_status.value}  # Outcome
