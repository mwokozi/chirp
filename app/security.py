# -*- coding: utf-8 -*-
"""Password hashing (Argon2 via pwdlib) and JWT helpers."""
from datetime import datetime, timedelta, timezone  # Token expiry maths

import jwt  # PyJWT
from fastapi.concurrency import run_in_threadpool  # Keep CPU-heavy hashing off the event loop
from pwdlib import PasswordHash  # pwdlib's password hasher
from pwdlib.hashers.argon2 import Argon2Hasher  # Argon2 implementation

from app.config import ApiSettings  # Token settings
from app.ids import new_uuid7  # Token ids
from app.models import Role  # Role enum

password_hash = PasswordHash((Argon2Hasher(),))  # Argon2-only hasher
DUMMY_HASH = password_hash.hash("timing-equaliser-password")  # Verified against when the user doesn't exist


async def hash_password(password: str) -> str:  # Hash without blocking the loop
    return await run_in_threadpool(password_hash.hash, password)  # Argon2 runs in a worker thread


async def verify_password(password: str, hashed: str) -> bool:  # Verify without blocking the loop
    return await run_in_threadpool(password_hash.verify, password, hashed)  # Argon2 verify in a worker thread


def create_access_token(user_id: str, role: Role, secret: str, api: ApiSettings) -> tuple[str, int]:  # Issue a signed JWT
    now = datetime.now(timezone.utc)  # Issue time
    lifetime = timedelta(minutes=api.access_token_minutes)  # Validity window
    claims = {  # Standard + custom claims
        "sub": user_id,  # Subject = user id
        "role": role.value,  # Role hint (authoritative role is re-read from cache/DB)
        "iat": now,  # Issued at
        "exp": now + lifetime,  # Expiry
        "jti": str(new_uuid7()),  # Unique token id
    }
    return jwt.encode(claims, secret, algorithm=api.jwt_algorithm), int(lifetime.total_seconds())  # Token + seconds to live


def decode_access_token(token: str, secret: str, api: ApiSettings) -> dict:  # Validate and decode a JWT
    return jwt.decode(token, secret, algorithms=[api.jwt_algorithm], options={"require": ["exp", "sub"]})  # Raises on any problem
