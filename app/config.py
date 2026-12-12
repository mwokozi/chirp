# -*- coding: utf-8 -*-
"""Typed settings. Each concern reads its own env file (UTF-8)."""
from functools import lru_cache  # Parse each env file only once
from typing import Literal, Optional  # Restrict values / allow None

from pydantic import Field  # Declarative validation constraints
from pydantic_settings import BaseSettings, SettingsConfigDict  # Settings base class and its config dict


class DbSettings(BaseSettings):  # Database settings, loaded from .db_env
    model_config = SettingsConfigDict(env_file=".db_env", env_file_encoding="utf-8", env_prefix="DB_", extra="ignore")  # Read DB_* from .db_env
    drivername: str = "postgresql+asyncpg"  # SQLAlchemy dialect + async driver
    host: str = "localhost"  # Postgres host
    port: int = 5432  # Postgres port
    name: str = "chirp"  # Database name
    username: str = "app_end_user"  # Restricted runtime role
    admin_username: str = "app_admin"  # Elevated role (admin routes only)
    migration_username: str = "chirp_owner"  # Owner role (Alembic only)
    pool_size: int = Field(10, ge=1)  # Persistent connections in the pool
    max_overflow: int = Field(20, ge=0)  # Extra connections allowed under burst
    pool_recycle: int = Field(1800, ge=-1)  # Seconds before a connection is recycled
    pool_timeout: int = Field(30, ge=1)  # Seconds to wait for a pooled connection
    admin_pool_size: int = Field(2, ge=1)  # Pool size for the admin engine
    admin_max_overflow: int = Field(2, ge=0)  # Overflow for the admin engine
    echo: bool = False  # Log SQL statements
    vault_secret_path: str = "chirp/db"  # Vault KV path holding one password per role


class ApiSettings(BaseSettings):  # API behaviour, loaded from .api_env
    model_config = SettingsConfigDict(env_file=".api_env", env_file_encoding="utf-8", env_prefix="API_", extra="ignore")  # Read API_* from .api_env
    environment: str = "development"  # Deployment label
    log_level: str = "INFO"  # Root log level
    jwt_algorithm: str = "HS256"  # Signing algorithm
    access_token_minutes: int = Field(30, ge=1)  # Token lifetime
    cookie_name: str = "access_token"  # Name of the http-only cookie
    cookie_secure: bool = True  # Only send cookie over HTTPS
    cookie_samesite: Literal["strict", "lax", "none"] = "strict"  # CSRF mitigation
    popular_friend_threshold: int = Field(125_000, ge=1)  # Friends count at which we fan out on read
    feed_max_items: int = Field(250, ge=1)  # Max feed rows kept per user
    feed_window_hours: int = Field(48, ge=1)  # Only posts newer than this are shown
    fanout_batch_size: int = Field(1000, ge=1, le=5000)  # Followers handled per DB round trip
    weight_friends: float = 0.5  # Weight: time friends spent on the post
    weight_correlated: float = 0.3  # Weight: behaviourally similar users
    weight_nearby: float = 0.15  # Weight: friends-of-friends
    weight_wide: float = 0.05  # Weight: everyone else
    rescore_interval_seconds: float = Field(5.0, gt=0)  # Background rescoring cadence
    vault_addr: str = "http://localhost:8200"  # Vault base URL
    vault_token: Optional[str] = None  # Dev token auth (prefer AppRole in prod)
    vault_role_id: Optional[str] = None  # AppRole role id
    vault_secret_id: Optional[str] = None  # AppRole secret id
    vault_mount: str = "secret"  # KV v2 mount point
    vault_verify: bool = True  # Verify Vault TLS certificate
    vault_app_secret_path: str = "chirp/app"  # KV path with jwt_secret and API keys


class CacheSettings(BaseSettings):  # Redis/cache settings, loaded from .cache_env
    model_config = SettingsConfigDict(env_file=".cache_env", env_file_encoding="utf-8", env_prefix="CACHE_", extra="ignore")  # Read CACHE_* from .cache_env
    redis_url: str = "redis://localhost:6379/0"  # Redis connection URL
    feed_ttl_seconds: int = Field(30, ge=1)  # Short TTL for feed pages
    default_ttl_seconds: int = Field(60, ge=1)  # Generic TTL
    user_ttl_seconds: int = Field(60, ge=1)  # Authenticated-user lookups
    friends_ttl_seconds: int = Field(30, ge=1)  # Friend lists
    comments_ttl_seconds: int = Field(15, ge=1)  # Comment lists
    cohort_ttl_seconds: int = Field(600, ge=1)  # Scoring cohorts
    bloom_key: str = "bloom:usernames"  # Redis key of the username bloom filter
    bloom_capacity: int = Field(10_000_000, ge=1000)  # Expected number of usernames
    bloom_error_rate: float = Field(0.001, gt=0, lt=1)  # Target false-positive rate


class ServerSettings(BaseSettings):  # Global limits, loaded from .env
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")  # Read plain vars from .env
    max_concurrent_requests: int = Field(500, ge=1)  # Semaphore permits
    queue_timeout_seconds: float = Field(5.0, gt=0)  # Max wait for a permit


@lru_cache  # Settings objects are immutable singletons
def get_db_settings() -> DbSettings:
    return DbSettings()  # Parse .db_env + environment


@lru_cache
def get_api_settings() -> ApiSettings:
    return ApiSettings()  # Parse .api_env + environment


@lru_cache
def get_cache_settings() -> CacheSettings:
    return CacheSettings()  # Parse .cache_env + environment


@lru_cache
def get_server_settings() -> ServerSettings:
    return ServerSettings()  # Parse .env + environment
