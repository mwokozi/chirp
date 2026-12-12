# -*- coding: utf-8 -*-
"""Posts, comments and interaction (dwell-time) reporting."""
import uuid  # UUID type

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status  # FastAPI primitives
from sqlalchemy import update  # SQL helper
from sqlmodel import select  # Query builder
from sqlmodel.ext.asyncio.session import AsyncSession  # Async session

from app.cache import Cache  # Cache facade
from app.config import get_api_settings  # Feed settings
from app.deps import CurrentUser, get_cache, get_current_user, get_session  # Dependencies
from app.feed_service import fan_out_post  # Push model
from app.models import Comment, Interaction, Post  # Tables
from app.schemas import CommentIn, CommentOut, InteractionIn, PostIn, PostOut  # Schemas
from app.workers import PENDING_KEY  # Rescore queue key

router = APIRouter(tags=["posts"])  # Route group


@router.post("/post", response_model=PostOut, status_code=status.HTTP_201_CREATED)  # Create a post
async def create_post(body: PostIn, request: Request, background: BackgroundTasks, me: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session)) -> Post:
    post = Post(author_id=me.user_id, content=body.content)  # UUIDv7 id and UTC timestamp assigned here
    session.add(post)  # Stage
    await session.commit()  # Persist before fan-out
    background.add_task(fan_out_post, request.app.state.sessionmaker, post.post_id, me.user_id, get_api_settings())  # Fan-out on write (skipped for popular authors)
    return post  # Serialised via PostOut


@router.post("/post/comment", response_model=CommentOut, status_code=status.HTTP_201_CREATED)  # Comment or reply
async def create_comment(body: CommentIn, me: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session), cache: Cache = Depends(get_cache)) -> Comment:
    post = (await session.exec(select(Post.post_id).where(Post.post_id == body.post_id, Post.deleted.is_(False)))).first()  # Post must exist
    if post is None:  # Missing or deleted
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Post not found")  # 404
    if body.response_to_id is not None:  # Reply: parent must belong to the same post
        parent = (await session.exec(select(Comment.comment_id).where(Comment.comment_id == body.response_to_id, Comment.post_id == body.post_id, Comment.deleted.is_(False)))).first()  # Parent lookup
        if parent is None:  # Invalid parent
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Parent comment not found on this post")  # 404
    comment = Comment(post_id=body.post_id, author_id=me.user_id, content=body.content, response_to_id=body.response_to_id)  # New row
    session.add(comment)  # Stage
    await session.commit()  # Persist
    await cache.delete(f"comments:{body.post_id}")  # Invalidate cached list
    return comment  # Serialised via CommentOut


@router.post("/post/interaction", status_code=status.HTTP_202_ACCEPTED)  # Report time spent on a post
async def report_interaction(body: InteractionIn, me: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session), cache: Cache = Depends(get_cache)) -> dict:
    exists = (await session.exec(select(Post.post_id).where(Post.post_id == body.post_id, Post.deleted.is_(False)))).first()  # Validate target
    if exists is None:  # Missing or deleted
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Post not found")  # 404
    session.add(Interaction(user_id=me.user_id, post_id=body.post_id, seconds=body.seconds))  # Record dwell time
    await session.commit()  # Persist
    await cache.redis.sadd(PENDING_KEY, str(body.post_id))  # Queue a debounced rescore
    return {"detail": "recorded"}  # Accepted


@router.get("/post/{post_id}", response_model=PostOut)  # Fetch one post
async def get_post(post_id: uuid.UUID, me: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session)) -> Post:
    post = (await session.exec(select(Post).where(Post.post_id == post_id, Post.deleted.is_(False)))).first()  # Load
    if post is None:  # Missing or deleted
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Post not found")  # 404
    return post  # Serialised via PostOut


@router.delete("/post/{post_id}", status_code=status.HTTP_204_NO_CONTENT)  # Soft-delete own post
async def delete_post(post_id: uuid.UUID, me: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session)) -> None:
    result = await session.exec(update(Post).where(Post.post_id == post_id, Post.author_id == me.user_id, Post.deleted.is_(False)).values(deleted=True).returning(Post.post_id).execution_options(synchronize_session=False))  # Owner-only soft delete
    if result.first() is None:  # Not found or not yours
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Post not found")  # 404
    await session.commit()  # Persist (feeds filter on deleted=false)


@router.get("/post/{post_id}/comments", response_model=list[CommentOut])  # List comments
async def list_comments(post_id: uuid.UUID, limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0), me: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session), cache: Cache = Depends(get_cache)):
    async def load() -> list[dict]:  # Cache-miss query
        rows = (await session.exec(select(Comment).where(Comment.post_id == post_id, Comment.deleted.is_(False)).order_by(Comment.comment_id).limit(limit).offset(offset))).all()  # UUIDv7 ids sort chronologically
        return [CommentOut.model_validate(r, from_attributes=True).model_dump(mode="json") for r in rows]  # JSON-able
    return await cache.cached(f"comments:{post_id}:{limit}:{offset}", cache.settings.comments_ttl_seconds, load)  # Read-through
