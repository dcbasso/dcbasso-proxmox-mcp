"""
auth.py — Static Bearer token middleware for HTTP/SSE transport.

Reads MCP_AUTH_TOKEN from the environment and rejects any request
that does not present it as a Bearer token in the Authorization header.
Only active when running in SSE transport mode; stdio is unaffected.
"""

from __future__ import annotations

import hmac
import os

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp


def load_auth_token() -> str | None:
    """Return MCP_AUTH_TOKEN from environment, or None if not set."""
    return os.environ.get("MCP_AUTH_TOKEN") or None


class StaticBearerMiddleware(BaseHTTPMiddleware):
    """
    Validates a static Bearer token on every incoming HTTP request.
    Returns 401 if the Authorization header is missing or the token does not match.
    """

    def __init__(self, app: ASGIApp, token: str) -> None:
        super().__init__(app)
        self._token = token

    async def dispatch(self, request: Request, call_next):
        auth_header = request.headers.get("authorization", "")
        if not auth_header.lower().startswith("bearer "):
            return JSONResponse(
                {"error": "unauthorized", "detail": "Bearer token required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not hmac.compare_digest(auth_header[7:].encode(), self._token.encode()):
            return JSONResponse(
                {"error": "unauthorized", "detail": "Invalid token"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        return await call_next(request)
