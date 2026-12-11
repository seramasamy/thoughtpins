"""Everything decided about a request before a route sees it.

Who is calling, whether the path is public, whether the private launch closes
it, whether the body is too big, and which rate limit applies. Split out of
api.py, which had grown past its size ratchet: these are one concern and none of
them are routes.
"""

from __future__ import annotations

import ipaddress
import re
import secrets
import uuid
from typing import Any

from fastapi import Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from thoughtpins.api_errors import error_response
from thoughtpins.api_route_policy import (
    is_invite_exempt_path,
    is_maintenance_allowed_path,
    is_public_path,
)
from thoughtpins.auth import authenticate_access_token, decode_access_token
from thoughtpins.config import config
from thoughtpins.invites import admitted as invite_admitted
from thoughtpins.users import get_or_create_default_user, get_user_by_api_key

# The upload routes carry a file as base64 JSON: the 36,000,000-character
# content_base64 cap in api_contracts.library, plus room for the other fields.
_UPLOAD_BODY_BYTES = 36_000_000 + 64 * 1024


def _extract_api_key(request: Request) -> str:
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth.split(" ", 1)[1].strip()
    return request.headers.get("X-API-Key", "").strip()


def _is_public_path(path: str) -> bool:
    return is_public_path(path)


def _resolve_request_user(request: Request, session, key: str | None):
    """Identify the caller from a bearer token, an API key, or open local mode.

    Order matters: a bearer token is the real user-facing path, the shared API
    key is operational, and the last branch only applies where authentication is
    switched off entirely. Lifted out of the middleware, which had grown past
    its complexity budget with the private-launch check added.
    """
    user = None
    bearer = request.headers.get("Authorization", "").lower().startswith("bearer ")
    if bearer and key:
        user = authenticate_access_token(session, key)
        payload = decode_access_token(key) if user else None
        request.state.auth_session_id = str((payload or {}).get("sid") or "") or None
    if user:
        return user
    # Compare bytes: a non-ASCII header made compare_digest raise, a 500 instead of a 401.
    if config.API_KEY and key and secrets.compare_digest(key.encode("utf-8"), config.API_KEY.encode("utf-8")):
        return get_or_create_default_user(session=session)
    if config.ALLOW_USER_API_KEYS and key:
        return get_user_by_api_key(key, session=session)
    if not config.REQUIRE_API_AUTH:
        return get_or_create_default_user(session=session)
    return None


def _is_invite_blocked(user, path: str) -> bool:
    """Whether the private launch closes this path to this account.

    Kept out of the middleware so the request path there stays readable; the
    decision itself is two questions, and both belong together.
    """
    return not invite_admitted(user) and not is_invite_exempt_path(path)


def _is_maintenance_allowed(request: Request) -> bool:
    if request.method in {"OPTIONS", "HEAD"}:
        return True
    if is_maintenance_allowed_path(request.url.path):
        return True
    if config.MAINTENANCE_ALLOW_READS and request.method == "GET":
        return True
    return False


# Unversioned spellings of the auth handlers. The same functions are mounted at
# both /register and /v1/auth/register; only the /v1 spelling matched the
# public rate-limit branch, so POST /register was an unauthenticated, unlimited
# account-creation endpoint. Neither shipping client uses it, which is exactly
# why it went unnoticed.
PUBLIC_AUTH_ALIASES = frozenset({"/register", "/login", "/refresh", "/logout"})
# Readiness answers anyone and checks the database, Redis and the vector store
# on every call; unlimited, a flood of it could hold every request thread.
PUBLIC_READINESS_PATHS = frozenset({"/ready", "/ready/api", "/v1/health/ready"})


def is_public_auth_path(path: str) -> bool:
    """Whether a public path is an auth endpoint, under either spelling."""
    return path.startswith("/v1/auth/") or path in PUBLIC_AUTH_ALIASES


def public_rate_limit_path(path: str) -> str:
    """The path a public request's allowance is counted under: one per endpoint.

    The legacy spellings share the allowance of the `/v1/auth/` route they
    alias, so `/register` and `/v1/auth/register` are not two allowances.
    """
    if path in PUBLIC_AUTH_ALIASES:
        return "/v1/auth" + path
    return path


def rate_limit_client(request: Request) -> str:
    """The client an allowance is counted for.

    An IPv6 client usually holds a whole /64, so the address alone would give
    it an endless supply of fresh allowances; the network is the client.
    """
    raw = _client_ip(request) or "unknown"
    try:
        address = ipaddress.ip_address(raw)
    except ValueError:
        return raw
    if address.version == 6:
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return raw


def has_nul_byte(request: Request) -> bool:
    """A NUL in the path or query cannot reach PostgreSQL; refuse it as a bad request."""
    if "\x00" in request.url.path:
        return True
    # The query is still percent-encoded on the URL; the parsed parameters are not.
    return any("\x00" in key or "\x00" in value for key, value in request.query_params.multi_items())


def is_nul_byte_error(exc: BaseException) -> bool:
    """psycopg2 refuses NUL inside a string literal with a ValueError, not a database error."""
    return isinstance(exc, ValueError) and "NUL" in str(exc)


def _client_ip(request: Request) -> str | None:
    # Rightmost entry, not leftmost. X-Forwarded-For is client-writable: the
    # sender can prepend any addresses it likes, and the only entry the edge
    # proxy vouches for is the one it appended itself — the last. Taking the
    # first let one machine rotate fake IPs through the header and dodge every
    # IP-keyed rate limit on the auth endpoints.
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.rsplit(",", 1)[-1].strip()
    return request.client.host if request.client else None


def _safe_request_id(raw: str | None) -> str:
    if raw:
        candidate = raw.strip()
        if 1 <= len(candidate) <= 128 and re.fullmatch(r"[A-Za-z0-9_.:-]+", candidate):
            return candidate
    return uuid.uuid4().hex


def request_body_limit(path: str) -> int:
    if path in {"/v1/uploads", "/v1/import/obsidian"}:
        return max(config.MAX_REQUEST_BODY_BYTES, _UPLOAD_BODY_BYTES)
    return config.MAX_REQUEST_BODY_BYTES


class RequestBodyLimit:
    """Refuse a body past its path's limit, counting the bytes as they arrive.

    Checking Content-Length alone let a chunked body, which carries none, be
    read and parsed in full whatever its size. Past the limit the app is told
    the client has gone, so no handler runs on a partial body, and the 413
    replaces whatever it answers. This wraps every other layer, so the
    idempotency check and the route both read through the count.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = request_body_limit(scope["path"])
        declared = Headers(scope=scope).get("content-length", "")
        if declared.isdigit() and int(declared) > limit:
            await _send_too_large(scope, receive, send)
            return
        received = 0
        started = refused = False

        async def counted_receive() -> Message:
            nonlocal received, refused
            if refused:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                refused = received > limit and not started
                if refused:
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if not refused:
                started = True
                await send(message)

        try:
            await self.app(scope, counted_receive, guarded_send)
        except Exception:
            # The app failing on the cut-off body is expected; anything else is not.
            if not refused:
                raise
        if refused:
            await _send_too_large(scope, receive, send)


async def _send_too_large(scope: Scope, receive: Receive, send: Send) -> None:
    request_id = _safe_request_id(Headers(scope=scope).get("x-request-id"))
    response = error_response(413, "payload_too_large", "Request body is too large", request_id)
    response.headers.update(_default_response_headers(scope["path"]))
    await response(scope, receive, send)


def _default_response_headers(path: str) -> dict[str, str]:
    """Headers a response carries unless its route set its own."""
    headers = _security_headers()
    if path.startswith("/v1/"):
        # Account data must not stay in a shared browser's cache after sign-out.
        headers["Cache-Control"] = "no-store"
    return headers


def _security_headers() -> dict[str, str]:
    if not config.SECURITY_HEADERS_ENABLED:
        return {}
    headers = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "camera=(), microphone=(self), geolocation=()",
    }
    if config.is_production():
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return headers


def _metric_path(request: Request) -> str:
    """The matched route template, so ids and names in a path never become keys.

    Raw paths let each request add a key (memory without bound) and showed one
    account's ids and names to anyone who could read the metrics.
    """
    route = request.scope.get("route")
    return getattr(route, "path", None) or "unmatched"


_route_templates: list[tuple[re.Pattern[str], str]] | None = None


def warm_rate_limit_buckets(app: Any) -> None:
    """Build the route templates once, at start-up, from the app's API description.

    Literal routes come first; a path that matches none falls back to its first
    two segments, which ids cannot multiply.
    """
    global _route_templates
    paths = app.openapi().get("paths", {})
    _route_templates = [
        (re.compile("/".join("[^/]+" if part.startswith("{") else re.escape(part) for part in path.split("/"))), path)
        for path in sorted(paths, key=lambda template: template.count("{"))
    ]


def _rate_limit_bucket(request: Request) -> str:
    """The API route a path belongs to, so an id or name in it shares one bucket.

    A raw-path key gave every id its own allowance.
    """
    if _route_templates is None:
        warm_rate_limit_buckets(request.app)
    assert _route_templates is not None
    path = request.url.path
    for pattern, template in _route_templates:
        if pattern.fullmatch(path):
            return template
    return "/" + "/".join(path.strip("/").split("/")[:2])


def _rate_limit_for_path(path: str, method: str = "GET") -> int:
    if is_public_auth_path(path):
        return config.RATE_LIMIT_AUTH_PER_MINUTE
    # Setting a password is a credential operation even though it is
    # authenticated; it was falling through to the 120/min default.
    if path == "/v1/account/password":
        return config.RATE_LIMIT_AUTH_PER_MINUTE
    # Reading the journal list is not an upload; the web app reads it on every visit.
    if (
        path in {"/v1/entries", "/v1/entries/async", "/v1/uploads", "/v1/import/obsidian", "/ingest"}
        and method != "GET"
    ):
        return config.RATE_LIMIT_INGEST_PER_MINUTE
    # The resumable vault-upload family carries large bodies but is not in the
    # exact-string set above, so it too fell to the default tier. Reading an
    # import's status is not an upload; the web app polls it while one runs.
    if path.startswith("/v1/import/obsidian/") and method != "GET":
        return config.RATE_LIMIT_INGEST_PER_MINUTE
    # Saving a URL fetches it inside the request; reading the library is not.
    if path == "/v1/library" and method == "POST":
        return config.RATE_LIMIT_INGEST_PER_MINUTE
    if path in {"/v1/ask", "/ask", "/v1/chat"}:
        return config.RATE_LIMIT_LLM_PER_MINUTE
    if path.startswith("/v1/export") or path.startswith("/export") or path.startswith("/v1/account/export"):
        return config.RATE_LIMIT_EXPORT_PER_MINUTE
    if path.startswith("/v1/safety/"):
        return config.RATE_LIMIT_ACCOUNT_PER_MINUTE
    # System status reaches the vector store and runs several counts per call.
    if path in {"/v1/me", "/v1/account", "/v1/health/deep"}:
        return config.RATE_LIMIT_ACCOUNT_PER_MINUTE
    return config.RATE_LIMIT_PER_MINUTE


def early_refusal(request: Request, request_id: str, error_response: Any) -> Any | None:
    """The response a request gets before any work: a NUL byte (400) or maintenance (503), or None."""
    if has_nul_byte(request):
        return error_response(400, "bad_request", "Text cannot contain NUL characters", request_id)
    return maintenance_refusal(request, request_id, error_response)


async def public_rate_limit_refusal(
    request: Request, request_id: str, error_response: Any, check_rate_limit: Any
) -> Any | None:
    """The 429 a public request gets past its allowance, or None.

    Only auth endpoints and readiness are counted: the rest of the public
    surface is static files and fixed answers. The limiter is passed in so the
    API module's own reference is used, which tests replace.
    """
    path = request.url.path
    if not (is_public_auth_path(path) or path in PUBLIC_READINESS_PATHS):
        return None
    key = f"public:{rate_limit_client(request)}:{public_rate_limit_path(path)}"
    allowed, retry_after = await run_in_threadpool(check_rate_limit, key, limit=_rate_limit_for_path(path))
    if allowed:
        return None
    return error_response(429, "rate_limit_exceeded", "Rate limit exceeded", request_id, retry_after=retry_after)


def maintenance_refusal(request: Request, request_id: str, error_response: Any) -> Any | None:
    """The 503 a request gets while maintenance mode is on, or None.

    Split out of the middleware to keep `api.py` inside its size ratchet. The
    `Retry-After` value is sent both as a header and in the error details:
    clients that read one and not the other are common, and the iOS app reads
    the body.
    """
    if not config.MAINTENANCE_MODE or _is_maintenance_allowed(request):
        return None
    return error_response(
        503,
        "maintenance_mode",
        config.MAINTENANCE_MESSAGE,
        request_id,
        retry_after=config.MAINTENANCE_RETRY_AFTER_SECONDS,
        details={"retry_after_seconds": config.MAINTENANCE_RETRY_AFTER_SECONDS},
    )
