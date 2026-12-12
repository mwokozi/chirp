# -*- coding: utf-8 -*-
"""HashiCorp Vault access (secrets are read once at startup)."""
from typing import Optional  # Optional typing helper

import hvac  # Vault client (synchronous)
from fastapi.concurrency import run_in_threadpool  # Run blocking calls off the event loop

from app.config import ApiSettings, get_api_settings  # Vault connection settings


def _client(api: ApiSettings) -> hvac.Client:  # Build and authenticate a client
    client = hvac.Client(url=api.vault_addr, verify=api.vault_verify)  # Connect to Vault
    if api.vault_role_id and api.vault_secret_id:  # Prefer AppRole when configured
        client.auth.approle.login(role_id=api.vault_role_id, secret_id=api.vault_secret_id)  # Exchange for a token
    else:  # Fall back to a static token (dev only)
        client.token = api.vault_token  # Use the provided token
    if not client.is_authenticated():  # Fail fast on bad credentials
        raise RuntimeError("Vault authentication failed")  # Abort startup
    return client  # Ready to read secrets


def read_secret_sync(path: str, api: Optional[ApiSettings] = None) -> dict:  # Blocking KV v2 read
    api = api or get_api_settings()  # Default to global settings
    response = _client(api).secrets.kv.v2.read_secret_version(  # Read latest secret version
        path=path, mount_point=api.vault_mount, raise_on_deleted_version=True  # Error if version deleted
    )
    return response["data"]["data"]  # Unwrap the KV v2 envelope


async def read_secret(path: str) -> dict:  # Async wrapper used by the app
    return await run_in_threadpool(read_secret_sync, path)  # Keep the event loop free
