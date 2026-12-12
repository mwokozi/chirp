# -*- coding: utf-8 -*-
"""Async engine / session factories built from configurable settings."""
from sqlalchemy.engine import URL  # Structured, password-safe URL object
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine  # Async engine helpers
from sqlmodel.ext.asyncio.session import AsyncSession  # SQLModel's async session (adds .exec)

from app.config import DbSettings  # Pool and URL settings


def build_db_url(settings: DbSettings, username: str, password: str) -> URL:  # Describe the connection with sqlalchemy URL
    return URL.create(  # Compose without string formatting (handles special characters)
        drivername=settings.drivername,  # e.g. postgresql+asyncpg
        username=username,  # Role name
        password=password,  # Role password fetched from Vault
        host=settings.host,  # Server host
        port=settings.port,  # Server port
        database=settings.name,  # Database name
    )


def build_engine(url: URL, *, pool_size: int, max_overflow: int, pool_recycle: int, pool_timeout: int, echo: bool) -> AsyncEngine:  # Create the pooled engine
    return create_async_engine(  # Async engine factory
        url,  # Connection URL
        pool_size=pool_size,  # Persistent pool size
        max_overflow=max_overflow,  # Burst connections
        pool_recycle=pool_recycle,  # Recycle stale connections
        pool_timeout=pool_timeout,  # Wait limit for a connection
        pool_pre_ping=True,  # Detect dead connections before use
        echo=echo,  # SQL logging
    )


def build_sessionmaker(engine: AsyncEngine) -> async_sessionmaker:  # Session factory bound to an engine
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)  # Keep attributes readable after commit
