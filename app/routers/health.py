# -*- coding: utf-8 -*-
"""Kubernetes liveness and readiness probes."""
import asyncio  # Timeouts
import logging  # Warnings

from fastapi import APIRouter, Request  # FastAPI primitives
from fastapi.responses import JSONResponse  # Explicit status codes
from sqlalchemy import text  # Raw SQL

router = APIRouter(tags=["ops"])  # Route group
logger = logging.getLogger(__name__)  # Module logger


@router.get("/health")  # Liveness: the process is up (no dependency checks, avoids restart storms)
async def health() -> dict:
    return {"status": "ok"}  # Always 200 while the event loop runs


@router.get("/ready")  # Readiness: dependencies reachable and not draining
async def ready(request: Request) -> JSONResponse:
    async def check_db() -> None:  # Postgres round trip
        async with request.app.state.sessionmaker() as session:  # Borrow a connection
            await session.exec(text("SELECT 1"))  # Trivial query

    async def check_redis() -> None:  # Redis round trip
        await request.app.state.cache.redis.ping()  # PING

    checks: dict[str, str] = {}  # Per-dependency results
    for name, probe in (("postgres", check_db), ("redis", check_redis)):  # Run each probe
        try:  # Bounded wait
            await asyncio.wait_for(probe(), timeout=2)  # Two-second budget
            checks[name] = "ok"  # Healthy
        except Exception as exc:  # Any failure
            logger.warning("readiness probe %s failed: %s", name, exc)  # Diagnostics
            checks[name] = "unavailable"  # Unhealthy
    ok = request.app.state.ready and all(v == "ok" for v in checks.values())  # Draining pods report not-ready
    return JSONResponse(status_code=200 if ok else 503, content={"status": "ready" if ok else "not_ready", "checks": checks})  # Probe response
