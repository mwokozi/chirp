# -*- coding: utf-8 -*-
"""Create an admin account: python -m scripts.create_admin <username> (password is prompted)."""
import asyncio  # Run async DB code
import getpass  # Hidden password prompt
import sys  # CLI args

from redis.asyncio import Redis  # Async Redis client
from sqlmodel import select  # Query builder

from app import bloom  # Username bloom filter
from app.config import get_cache_settings, get_db_settings  # Settings
from app.db import build_db_url, build_engine, build_sessionmaker  # DB factories
from app.models import Role, User  # Tables
from app.schemas import RegisterIn  # Reuse username/password validation
from app.security import password_hash  # Argon2 hasher (sync is fine in a CLI)
from app.vault import read_secret_sync  # Role passwords from Vault


async def main(username: str, password: str) -> None:  # Insert the admin
    data = RegisterIn(username=username, password=password)  # Validate input
    db = get_db_settings()  # DB settings
    pw = read_secret_sync(db.vault_secret_path)[db.admin_username]  # Admin role password
    engine = build_engine(build_db_url(db, db.admin_username, pw), pool_size=1, max_overflow=0, pool_recycle=300, pool_timeout=10, echo=False)  # Admin engine
    async with build_sessionmaker(engine)() as session:  # Open a session
        if (await session.exec(select(User.user_id).where(User.username == data.username))).first():  # Already exists
            sys.exit("username already exists")  # Abort
        session.add(User(username=data.username, hashed_password=password_hash.hash(data.password), role=Role.admin))  # Stage admin
        await session.commit()  # Persist
    await engine.dispose()  # Close pool
    cache_settings = get_cache_settings()  # Redis settings
    redis = Redis.from_url(cache_settings.redis_url, decode_responses=True)  # Client
    await bloom.add(redis, cache_settings.bloom_key, data.username)  # Keep the filter in sync
    await redis.aclose()  # Close Redis
    print(f"admin '{data.username}' created")  # Confirmation


if __name__ == "__main__":  # CLI entry
    if len(sys.argv) != 2:  # Usage check
        sys.exit("usage: python -m scripts.create_admin <username>")  # Help text
    asyncio.run(main(sys.argv[1], getpass.getpass("Password: ")))  # Prompt and run
