# -*- coding: utf-8 -*-
"""Application entrypoint: wiring, lifespan and middleware."""
import asyncio  # Background task management
import contextlib  # Suppress cancellation errors
import logging  # Startup/shutdown logging
from contextlib import asynccontextmanager  # Lifespan helper

from fastapi import FastAPI, Request  # FastAPI primitives
from fastapi.responses import JSONResponse  # Error responses
from redis.asyncio import Redis  # Async Redis client

from app import bloom  # Username bloom filter
from app.cache import Cache  # Cache facade
from app.config import get_api_settings, get_cache_settings, get_db_settings, get_server_settings  # Settings
from app.db import build_db_url, build_engine, build_sessionmaker  # DB factories
from app.logging_conf import configure_logging, request_id_ctx  # Logging
from app.middleware import ConcurrencyLimitMiddleware, RequestIdMiddleware  # Middleware
from app.routers import admin, auth, feed, friends, health, posts  # Routers
from app.vault import read_secret  # Vault access
from app.workers import rescore_loop  # Background worker

api_settings = get_api_settings()  # API settings (also needed at import time)
configure_logging(api_settings.log_level)  # Structured logging with request ids
logger = logging.getLogger("app")  # Application logger


@asynccontextmanager  # Startup/shutdown handler
async def lifespan(app: FastAPI):
    db, cache_settings = get_db_settings(), get_cache_settings()  # Remaining settings
    app_secrets = await read_secret(api_settings.vault_app_secret_path)  # jwt_secret and API keys from Vault
    db_secrets = await read_secret(db.vault_secret_path)  # Role passwords from Vault
    engine = build_engine(build_db_url(db, db.username, db_secrets[db.username]), pool_size=db.pool_size, max_overflow=db.max_overflow, pool_recycle=db.pool_recycle, pool_timeout=db.pool_timeout, echo=db.echo)  # Restricted runtime engine
    admin_engine = build_engine(build_db_url(db, db.admin_username, db_secrets[db.admin_username]), pool_size=db.admin_pool_size, max_overflow=db.admin_max_overflow, pool_recycle=db.pool_recycle, pool_timeout=db.pool_timeout, echo=db.echo)  # Elevated engine
    redis = Redis.from_url(cache_settings.redis_url, decode_responses=True)  # Shared Redis client
    app.state.api_settings = api_settings  # Expose settings to workers
    app.state.jwt_secret = app_secrets["jwt_secret"]  # Signing key (never logged)
    app.state.api_keys = {k: v for k, v in app_secrets.items() if k != "jwt_secret"}  # Remaining Vault secrets (third-party API keys)
    app.state.sessionmaker = build_sessionmaker(engine)  # Runtime session factory
    app.state.admin_sessionmaker = build_sessionmaker(admin_engine)  # Admin session factory
    app.state.cache = Cache(redis, cache_settings)  # Cache facade
    app.state.ready = True  # Readiness flag
    await bloom.ensure_filter(redis, cache_settings, app.state.sessionmaker)  # Create/backfill the username bloom filter
    worker = asyncio.create_task(rescore_loop(app))  # Start engagement rescoring
    logger.info("startup complete")  # Marker
    yield  # Serve traffic
    app.state.ready = False  # Tell Kubernetes to stop routing here
    worker.cancel()  # Stop the worker
    with contextlib.suppress(asyncio.CancelledError):  # Expected
        await worker  # Wait for it to finish
    await redis.aclose()  # Close Redis
    await engine.dispose()  # Close runtime pool
    await admin_engine.dispose()  # Close admin pool


app = FastAPI(title="Chirp", lifespan=lifespan)  # Application object
server = get_server_settings()  # Global limits from .env
app.add_middleware(ConcurrencyLimitMiddleware, max_concurrent=server.max_concurrent_requests, queue_timeout=server.queue_timeout_seconds)  # Semaphore limiter (inner)
app.add_middleware(RequestIdMiddleware)  # UUIDv7 request id + access log (outermost: last added)

for module in (auth, friends, posts, feed, admin, health):  # Register all routers
    app.include_router(module.router)  # Mount


@app.exception_handler(Exception)  # Last-resort handler
async def unhandled(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error")  # Full traceback with the request id
    return JSONResponse(status_code=500, content={"detail": "Internal server error", "request_id": request_id_ctx.get()})  # Safe body
