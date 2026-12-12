# -*- coding: utf-8 -*-
"""FastAPI dependencies: sessions, cache, cookie-based OAuth2, RBAC."""
import uuid  # UUID parsing
from dataclasses import dataclass  # Light-weight identity object
from typing import AsyncIterator  # Generator typing

import jwt  # PyJWT errors
from fastapi import Depends, HTTPException, Request, status  # FastAPI primitives
from fastapi.security import OAuth2PasswordBearer  # Base class for the OAuth2 scheme
from sqlmodel import select  # Query builder
from sqlmodel.ext.asyncio.session import AsyncSession  # Async session

from app.cache import Cache  # Cache facade
from app.config import get_api_settings  # Cookie/JWT settings
from app.models import Role, User  # Domain models
from app.security import decode_access_token  # JWT validation


class OAuth2PasswordCookie(OAuth2PasswordBearer):  # OAuth2 scheme that reads the http-only cookie
    async def __call__(self, request: Request) -> str:  # Extract the token
        token = request.cookies.get(get_api_settings().cookie_name)  # JWT travels only in the cookie
        if not token:  # Not logged in
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})  # 401
        return token  # Raw JWT


oauth2_scheme = OAuth2PasswordCookie(tokenUrl="token")  # Documented in OpenAPI as the password flow


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:  # Runtime (restricted-role) session
    async with request.app.state.sessionmaker() as session:  # Open session
        yield session  # Hand to the endpoint; closed afterwards


async def get_admin_session(request: Request) -> AsyncIterator[AsyncSession]:  # Elevated-role session
    async with request.app.state.admin_sessionmaker() as session:  # Open admin session
        yield session  # Hand to the endpoint; closed afterwards


def get_cache(request: Request) -> Cache:  # Cache accessor
    return request.app.state.cache  # Created in lifespan


@dataclass(frozen=True)  # Immutable identity
class CurrentUser:  # Authenticated caller
    user_id: uuid.UUID  # Id
    username: str  # Handle
    role: Role  # Role


async def get_current_user(  # Resolve the caller from the cookie JWT
    request: Request,  # For app.state
    token: str = Depends(oauth2_scheme),  # Raw JWT from cookie
    session: AsyncSession = Depends(get_session),  # DB session
    cache: Cache = Depends(get_cache),  # Cache
) -> CurrentUser:
    credentials_error = HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"})  # Reusable 401
    try:  # Validate signature and expiry
        claims = decode_access_token(token, request.app.state.jwt_secret, get_api_settings())  # Decode JWT
        user_id = uuid.UUID(claims["sub"])  # Subject id
    except (jwt.PyJWTError, ValueError, KeyError):  # Any token problem
        raise credentials_error  # Reject

    async def load() -> dict | None:  # Cache miss loader
        user = (await session.exec(select(User).where(User.user_id == user_id))).first()  # Fetch user
        if user is None:  # Unknown id
            return None  # Not cached
        return {"user_id": str(user.user_id), "username": user.username, "role": user.role.value, "is_active": user.is_active}  # JSON-able snapshot

    data = await cache.cached(f"user:{user_id}", cache.settings.user_ttl_seconds, load)  # Short-lived cache
    if data is None or not data["is_active"]:  # Deleted or disabled
        raise credentials_error  # Reject
    return CurrentUser(user_id=user_id, username=data["username"], role=Role(data["role"]))  # Authoritative role comes from DB/cache


def require_role(*roles: Role):  # RBAC dependency factory
    async def checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:  # Enforce the role list
        if user.role not in roles:  # Not permitted
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient permissions")  # 403
        return user  # Allowed
    return checker  # Dependency callable
