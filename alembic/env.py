# -*- coding: utf-8 -*-
"""Async Alembic environment. Connects as the owner role; its password comes from Vault."""
import asyncio  # Run the async migration
from logging.config import fileConfig  # Apply alembic.ini logging

from alembic import context  # Alembic runtime context
from sqlalchemy.engine import Connection  # Sync connection type used by migrations
from sqlalchemy.ext.asyncio import create_async_engine  # Async engine factory
from sqlmodel import SQLModel  # Metadata container

from app import models  # noqa: F401  (import registers every table on the metadata)
from app.config import get_db_settings  # DB settings
from app.db import build_db_url  # URL builder
from app.vault import read_secret_sync  # Vault access (blocking is fine in a CLI)

config = context.config  # Alembic config object
if config.config_file_name:  # Configure logging when an ini file is present
    fileConfig(config.config_file_name)  # Apply it
target_metadata = SQLModel.metadata  # Used by autogenerate


def _url():  # Owner-role connection URL
    settings = get_db_settings()  # Pool/URL settings
    password = read_secret_sync(settings.vault_secret_path)[settings.migration_username]  # Owner password from Vault
    return build_db_url(settings, settings.migration_username, password)  # sqlalchemy URL object


def _run(connection: Connection) -> None:  # Execute migrations on a sync-style connection
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)  # Bind context
    with context.begin_transaction():  # Wrap in a transaction
        context.run_migrations()  # Apply


async def _run_async() -> None:  # Drive the async engine
    engine = create_async_engine(_url())  # Short-lived engine
    async with engine.connect() as connection:  # Open a connection
        await connection.run_sync(_run)  # Bridge to sync migration code
    await engine.dispose()  # Release resources


if context.is_offline_mode():  # SQL-script mode is unsupported (passwords come from Vault at runtime)
    raise RuntimeError("Offline mode is not supported")  # Explicit failure
asyncio.run(_run_async())  # Online migration
