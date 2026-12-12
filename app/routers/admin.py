# -*- coding: utf-8 -*-
"""Admin-only routes. They use the elevated Postgres role AND require the admin app role (defence in depth)."""
import uuid  # UUID type

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status  # FastAPI primitives
from sqlalchemy import delete, update  # SQL helpers
from sqlmodel import select  # Query builder
from sqlmodel.ext.asyncio.session import AsyncSession  # Async session

from app.deps import CurrentUser, get_admin_session, require_role  # Dependencies
from app.models import FeedItem, Post, Role, User  # Tables
from app.schemas import RoleChangeIn, UserOut  # Schemas

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_role(Role.admin))])  # Every route requires admin


@router.get("/users", response_model=list[UserOut])  # List accounts
async def list_users(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), session: AsyncSession = Depends(get_admin_session)):
    return (await session.exec(select(User).order_by(User.created_at).limit(limit).offset(offset))).all()  # Page of users


@router.put("/users/{username}/role", response_model=UserOut)  # Change a role
async def set_role(username: str, body: RoleChangeIn, request: Request, session: AsyncSession = Depends(get_admin_session)):
    user = (await session.exec(update(User).where(User.username == username.strip().lower()).values(role=body.role).returning(User).execution_options(synchronize_session=False))).first()  # Update and return
    if user is None:  # Unknown user
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")  # 404
    await session.commit()  # Persist
    await request.app.state.cache.delete(f"user:{user.user_id}")  # Drop the cached identity so the new role applies immediately
    return user  # Serialised via UserOut


@router.delete("/post/{post_id}", status_code=status.HTTP_204_NO_CONTENT)  # Moderation takedown
async def take_down_post(post_id: uuid.UUID, session: AsyncSession = Depends(get_admin_session)) -> None:
    result = await session.exec(update(Post).where(Post.post_id == post_id).values(deleted=True).returning(Post.post_id).execution_options(synchronize_session=False))  # Soft delete
    if result.first() is None:  # Unknown post
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Post not found")  # 404
    await session.exec(delete(FeedItem).where(FeedItem.feed_object == post_id).execution_options(synchronize_session=False))  # Purge from every feed (needs DELETE, admin role only)
    await session.commit()  # Persist
