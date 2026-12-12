# -*- coding: utf-8 -*-
"""Pure-ASGI middleware: request id (UUIDv7) + logging, and a global concurrency limiter."""
import asyncio  # Semaphore and timeouts
import logging  # Access logging
import time  # Request timing

from starlette.datastructures import MutableHeaders  # Header mutation on responses
from starlette.responses import JSONResponse  # Early 503 responses
from starlette.types import ASGIApp, Message, Receive, Scope, Send  # ASGI typing

from app.ids import new_uuid7  # UUIDv7 generator
from app.logging_conf import request_id_ctx  # Context variable read by the log filter

logger = logging.getLogger("app.access")  # Access logger


class RequestIdMiddleware:  # Outermost middleware
    def __init__(self, app: ASGIApp) -> None:  # Store the wrapped app
        self.app = app  # Next ASGI callable

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:  # ASGI entry point
        if scope["type"] != "http":  # Ignore websocket/lifespan scopes
            await self.app(scope, receive, send)  # Pass through
            return  # Done
        request_id = str(new_uuid7())  # One global UUIDv7 per request
        token = request_id_ctx.set(request_id)  # Expose it to the logger
        scope.setdefault("state", {})["request_id"] = request_id  # Also available as request.state.request_id
        started = time.perf_counter()  # Start timer
        status = {"code": 500}  # Mutable holder updated by the send wrapper

        async def send_wrapper(message: Message) -> None:  # Intercept the response
            if message["type"] == "http.response.start":  # Headers are being sent
                status["code"] = message["status"]  # Remember the status
                MutableHeaders(scope=message)["X-Request-ID"] = request_id  # Echo the id to the client
            await send(message)  # Forward unchanged

        try:  # Always log and clean up
            await self.app(scope, receive, send_wrapper)  # Run the application
        finally:  # Runs on success and failure
            elapsed = (time.perf_counter() - started) * 1000  # Milliseconds
            logger.info("%s %s -> %s (%.1f ms)", scope["method"], scope["path"], status["code"], elapsed)  # Access log line
            request_id_ctx.reset(token)  # Restore the previous context value


class ConcurrencyLimitMiddleware:  # Caps requests in flight system-wide
    def __init__(self, app: ASGIApp, max_concurrent: int, queue_timeout: float, exempt_paths: tuple[str, ...] = ("/health", "/ready")) -> None:  # Configure limiter
        self.app = app  # Next ASGI callable
        self.semaphore = asyncio.Semaphore(max_concurrent)  # Permits configured via .env
        self.queue_timeout = queue_timeout  # Max wait for a permit
        self.exempt_paths = exempt_paths  # Probes must never be starved

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:  # ASGI entry point
        if scope["type"] != "http" or scope["path"] in self.exempt_paths:  # Skip non-HTTP and probes
            await self.app(scope, receive, send)  # Pass through
            return  # Done
        try:  # Wait for a permit, but not forever
            await asyncio.wait_for(self.semaphore.acquire(), timeout=self.queue_timeout)  # Acquire permit
        except asyncio.TimeoutError:  # System saturated
            response = JSONResponse({"detail": "Server is busy, retry shortly"}, status_code=503, headers={"Retry-After": "1"})  # Shed load
            await response(scope, receive, send)  # Send 503
            return  # Done
        try:  # Hold the permit while processing
            await self.app(scope, receive, send)  # Run the application
        finally:  # Always give the permit back
            self.semaphore.release()  # Release permit
