# -*- coding: utf-8 -*-
"""Registration, login (http-only JWT cookie) and logout."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status  # FastAPI primitives
from fastapi.security import OAuth2PasswordRequestForm  # Standard OAuth2 password form
from sqlalchemy.exc import IntegrityError  # Unique-constraint races
from sqlmodel import select  # Query builder
from sqlmodel.ext.asyncio.session import AsyncSession  # Async session

from app import bloom  # Username bloom filter
from app.config import get_api_settings  # Cookie/JWT settings
from app.deps import get_session  # DB session dependency
from app.models import User  # User table
from app.schemas import RegisterIn, UserOut  # Schemas
from app.security import DUMMY_HASH, create_access_token, hash_password, verify_password  # Crypto helpers

router = APIRouter(tags=["auth"])  # Route group


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)  # Create an account
async def register(body: RegisterIn, request: Request, session: AsyncSession = Depends(get_session)) -> User:
    cache = request.app.state.cache  # Cache facade (holds the Redis client)
    if await bloom.might_exist(cache.redis, cache.settings.bloom_key, body.username):  # "Maybe taken" -> verify in the DB
        taken = (await session.exec(select(User.user_id).where(User.username == body.username))).first()  # Authoritative check
        if taken is not None:  # Really taken
            raise HTTPException(status.HTTP_409_CONFLICT, "Username already taken")  # 409
    # A negative bloom answer means "definitely available": the DB read above is skipped.
    user = User(username=body.username, hashed_password=await hash_password(body.password))  # Argon2 hash computed in a thread
    await bloom.add(cache.redis, cache.settings.bloom_key, body.username)  # Add first: a false positive is harmless, a false negative is not
    session.add(user)  # Stage the row
    try:  # The unique constraint is the final arbiter under races
        await session.commit()  # Persist
    except IntegrityError:  # Someone registered the name concurrently
        await session.rollback()  # Reset the session
        raise HTTPException(status.HTTP_409_CONFLICT, "Username already taken")  # 409
    return user  # Serialised via UserOut


@router.post("/token")  # OAuth2 password flow; token is delivered as an http-only cookie
async def login(request: Request, response: Response, form: OAuth2PasswordRequestForm = Depends(), session: AsyncSession = Depends(get_session)) -> dict:
    api = get_api_settings()  # Cookie/JWT settings
    user = (await session.exec(select(User).where(User.username == form.username.strip().lower()))).first()  # Look up the account
    valid = await verify_password(form.password, user.hashed_password if user else DUMMY_HASH)  # Always run Argon2 to equalise timing
    if user is None or not valid or not user.is_active:  # Same error for every failure mode
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect username or password", headers={"WWW-Authenticate": "Bearer"})  # 401
    token, expires_in = create_access_token(str(user.user_id), user.role, request.app.state.jwt_secret, api)  # Signed JWT
    response.set_cookie(key=api.cookie_name, value=token, max_age=expires_in, httponly=True, secure=api.cookie_secure, samesite=api.cookie_samesite, path="/")  # JS can never read it
    return {"detail": "authenticated", "expires_in": expires_in}  # Token is intentionally not in the body


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)  # Clear the cookie
async def logout(response: Response) -> None:
    response.delete_cookie(get_api_settings().cookie_name, path="/")  # Expire the cookie client-side
