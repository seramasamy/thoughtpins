"""Metadata, health, and metrics API routes."""

from __future__ import annotations

import asyncio
import time
from functools import partial
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel

from thoughtpins.build_info import normalize_revision, source_revision
from thoughtpins.config import config, public_client_url
from thoughtpins.runtime_health import build_deep_health_checks, build_readiness_checks, deep_health_status

ERROR_CODE_DOCS: dict[str, str] = {
    "bad_request": "The request shape is valid JSON but violates an endpoint rule.",
    "unauthorized": "Authentication credentials are missing, expired, or invalid.",
    "forbidden": "The caller is authenticated but not allowed to perform the action.",
    "not_found": "The requested resource does not exist for the authenticated user.",
    "conflict": "The request conflicts with existing data, such as duplicate registration.",
    "payload_too_large": "The request body exceeds MAX_REQUEST_BODY_BYTES.",
    "rate_limit_exceeded": "The caller exceeded the configured rate limit tier.",
    "usage_budget_exceeded": "The account or deployment reached its configured AI spend budget for the month.",
    "validation_error": "FastAPI/Pydantic rejected the request parameters or body.",
    "internal_error": "An unexpected server error occurred.",
    "maintenance_mode": "The deployment is temporarily in maintenance mode; retry after the supplied Retry-After value.",
}


class ClientConfigResponse(BaseModel):
    app_name: str
    api_version: str
    environment: str
    auth_required: bool
    registration_locked: bool

    oauth_google_enabled: bool
    oauth_apple_enabled: bool
    # Public by design: an OAuth client ID appears in the page source of every
    # site using these providers. Served here so rotating it does not require a
    # frontend rebuild.
    oauth_google_client_id: str | None = None
    oauth_apple_client_id: str | None = None
    magic_link_enabled: bool = False
    # Private launch. Told to the client before sign-in so the sign-up screen can
    # say what happens next instead of surprising people after they register.
    invite_required: bool = False
    invite_request_email: str = ""
    voice_archive_enabled: bool
    ai_processing: str
    memory_context_mode: str
    privacy_policy_url: str | None = None
    terms_url: str | None = None
    support_url: str | None = None
    account_deletion_url: str | None = None
    ai_disclosure_url: str | None = None
    legal_document_version: str
    minimum_supported_clients: dict[str, str]
    recommended_clients: dict[str, str]
    store_urls: dict[str, str | None]
    maintenance_mode: bool
    maintenance_message: str | None = None
    maintenance_retry_after_seconds: int | None = None
    maintenance_allow_reads: bool = True


def create_metadata_router(
    *,
    start_time: float,
    request_counts: dict[tuple[str, str, int], int],
    request_durations: list[float],
    current_user_dependency: Callable,
) -> APIRouter:
    router = APIRouter()

    @router.get("/health")
    @router.head("/health")
    @router.get("/v1/health", include_in_schema=False)
    @router.head("/v1/health", include_in_schema=False)
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "uptime_seconds": round(time.time() - start_time, 1),
            "version": config.API_VERSION,
            # The commit this process was built from. `version` is a release
            # label that stays fixed from one deployment to the next; this is
            # what says whether production is running what GitHub main holds.
            "revision": source_revision(),
            "environment": config.ENVIRONMENT,
            "auth_required": config.REQUIRE_API_AUTH,
            "maintenance_mode": config.MAINTENANCE_MODE,
        }

    @router.get("/ready", include_in_schema=False)
    @router.head("/ready", include_in_schema=False)
    @router.get("/v1/health/ready", include_in_schema=False)
    @router.head("/v1/health/ready", include_in_schema=False)
    async def readiness() -> JSONResponse:
        return await _readiness_response(api_only=False)

    # Railway's deploy health check. A suspended vector store or a stopped worker
    # used to fail every API deploy, including the one shipping the fix, and a
    # dead worker stopped the deploy script before it reached the worker.
    # /ready stays the full verdict the deploy script and monitors read.
    @router.get("/ready/api", include_in_schema=False)
    @router.head("/ready/api", include_in_schema=False)
    async def api_readiness() -> JSONResponse:
        return await _readiness_response(api_only=True)

    async def _readiness_response(*, api_only: bool) -> JSONResponse:
        check = partial(build_readiness_checks, api_only=True) if api_only else build_readiness_checks
        try:
            checks = await asyncio.wait_for(run_in_threadpool(check), timeout=5.0)
        except TimeoutError:
            return JSONResponse(
                status_code=503,
                content={
                    "status": "not_ready",
                    "checks": {"runtime": "timeout"},
                    "revision": {"api": source_revision(), "worker": None},
                },
            )
        ready = deep_health_status(checks) == "ok"
        worker = checks.get("worker")
        return JSONResponse(
            status_code=200 if ready else 503,
            content={
                "status": "ready" if ready else "not_ready",
                "checks": {name: str(check.get("status") or "unknown") for name, check in checks.items()},
                # API and worker deploy separately and once ran builds five days
                # apart. Reported, not judged: a rolling deploy is briefly mixed.
                "revision": {
                    "api": source_revision(),
                    "worker": normalize_revision(worker.get("revision")) if isinstance(worker, dict) else None,
                },
            },
        )

    @router.get("/v1/errors", tags=["metadata"])
    async def error_catalog() -> dict[str, Any]:
        return {
            "envelope": {
                "error": {
                    "code": "validation_error",
                    "message": "Request validation failed",
                    "request_id": "the X-Request-ID response header value",
                    "details": [],
                }
            },
            "codes": ERROR_CODE_DOCS,
        }

    @router.get("/v1/client-config", response_model=ClientConfigResponse, tags=["metadata"])
    async def client_config() -> ClientConfigResponse:
        return ClientConfigResponse(
            app_name=config.APP_NAME,
            api_version=config.API_VERSION,
            environment=config.ENVIRONMENT,
            auth_required=config.REQUIRE_API_AUTH,
            registration_locked=config.SYSTEM_LOCKED,
            oauth_google_enabled=bool(config.GOOGLE_OAUTH_CLIENT_IDS),
            oauth_apple_enabled=bool(config.APPLE_OAUTH_CLIENT_IDS),
            oauth_google_client_id=(config.GOOGLE_OAUTH_CLIENT_IDS[0] if config.GOOGLE_OAUTH_CLIENT_IDS else None),
            oauth_apple_client_id=(config.APPLE_OAUTH_WEB_CLIENT_ID or None if config.APPLE_OAUTH_CLIENT_IDS else None),
            magic_link_enabled=bool(config.MAGIC_LINK_ENABLED),
            invite_required=bool(config.INVITE_ONLY),
            invite_request_email=config.INVITE_REQUEST_EMAIL,
            voice_archive_enabled=config.VOICE_ARCHIVE_ENABLED,
            ai_processing="configured",
            memory_context_mode=config.MEMORY_CONTEXT_MODE,
            privacy_policy_url=config.PRIVACY_POLICY_URL or "/privacy",
            terms_url=config.TERMS_URL or "/terms",
            support_url=config.SUPPORT_URL or "/support",
            account_deletion_url=config.ACCOUNT_DELETION_URL or "/account/delete",
            ai_disclosure_url=config.AI_DISCLOSURE_URL or "/ai-disclosure",
            legal_document_version=config.LEGAL_DOCUMENT_VERSION,
            minimum_supported_clients={
                "ios": config.MIN_IOS_VERSION,
                "android": config.MIN_ANDROID_VERSION,
                "web": config.MIN_WEB_VERSION,
            },
            recommended_clients={
                "ios": config.RECOMMENDED_IOS_VERSION,
                "android": config.RECOMMENDED_ANDROID_VERSION,
                "web": config.RECOMMENDED_WEB_VERSION,
            },
            # public_client_url, not `or None`: a value a Windows shell rewrote
            # into a filesystem path is served to every client, used to build
            # update links, and printed verbatim in the web app's legal screen.
            # Serving nothing is better than serving a path that goes nowhere.
            store_urls={
                "ios": public_client_url(config.IOS_STORE_URL),
                "android": public_client_url(config.ANDROID_STORE_URL),
                "web": public_client_url(config.WEB_APP_URL),
            },
            maintenance_mode=config.MAINTENANCE_MODE,
            maintenance_message=config.MAINTENANCE_MESSAGE if config.MAINTENANCE_MODE else None,
            maintenance_retry_after_seconds=config.MAINTENANCE_RETRY_AFTER_SECONDS if config.MAINTENANCE_MODE else None,
            maintenance_allow_reads=config.MAINTENANCE_ALLOW_READS,
        )

    def _worker_gauge(field: str) -> str:
        """One worker/queue number, or -1 when it cannot be read.

        -1 rather than 0: a scraper cannot tell "zero jobs waiting" from "could
        not reach Redis", and alerting on the wrong one of those is worse than
        not alerting.
        """
        try:
            from thoughtpins.jobs import worker_health

            health = worker_health()
        except Exception:
            # `up` is the one gauge where unknown must read as down: a monitor
            # that cannot reach the worker should alert, not shrug.
            return "0" if field == "up" else "-1"
        if field == "up":
            return "1" if health.get("status") == "ok" else "0"
        value = health.get(field)
        return str(int(value)) if isinstance(value, (int, float)) else "-1"

    @router.get("/v1/metrics", response_class=PlainTextResponse)
    def metrics(request: Request, user_id: str = Depends(current_user_dependency)) -> str:
        del user_id
        # Request counts describe every account's traffic; they are for the operator.
        if not getattr(request.state, "user_is_admin", False):
            raise HTTPException(status_code=403, detail="Admin access required")
        counts = request_counts.copy()
        total = sum(counts.values())
        durations = sorted(request_durations)
        p95 = durations[int(len(durations) * 0.95) - 1] if durations else 0.0
        lines = [
            "# HELP thoughtpins_requests_total Total HTTP requests by method, path, and status.",
            "# TYPE thoughtpins_requests_total counter",
        ]
        for (method, path, status_code), count in sorted(counts.items()):
            safe_path = path.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(
                f'thoughtpins_requests_total{{method="{method}",path="{safe_path}",status="{status_code}"}} {count}'
            )
        lines.extend(
            [
                "# HELP thoughtpins_request_duration_seconds_p95 Rolling in-process p95 request duration.",
                "# TYPE thoughtpins_request_duration_seconds_p95 gauge",
                f"thoughtpins_request_duration_seconds_p95 {p95:.6f}",
                "# HELP thoughtpins_uptime_seconds Process uptime in seconds.",
                "# TYPE thoughtpins_uptime_seconds gauge",
                f"thoughtpins_uptime_seconds {time.time() - start_time:.1f}",
                # The two numbers an alert would actually fire on. Both were
                # already computed by worker_health() and both were reachable
                # only inside JSON from an authenticated endpoint, or flattened
                # to an "ok"/"error" string by /ready -- so the one surface a
                # scraper reads carried no queue or worker signal at all.
                #
                # A stalled worker is the failure that costs the most and shows
                # the least: the API stays green, requests succeed, and entries
                # simply never finish processing.
                "# HELP thoughtpins_worker_heartbeat_age_seconds Seconds since the worker last reported in.",
                "# TYPE thoughtpins_worker_heartbeat_age_seconds gauge",
                f"thoughtpins_worker_heartbeat_age_seconds {_worker_gauge('heartbeat_age_seconds')}",
                "# HELP thoughtpins_queue_depth Jobs waiting in the ingestion queue.",
                "# TYPE thoughtpins_queue_depth gauge",
                f"thoughtpins_queue_depth {_worker_gauge('queue_depth')}",
                "# HELP thoughtpins_worker_up 1 when the worker heartbeat is fresh, 0 otherwise.",
                "# TYPE thoughtpins_worker_up gauge",
                f"thoughtpins_worker_up {_worker_gauge('up')}",
                "# HELP thoughtpins_requests_in_memory_total Total requests seen by this process.",
                "# TYPE thoughtpins_requests_in_memory_total counter",
                f"thoughtpins_requests_in_memory_total {total}",
            ]
        )
        return "\n".join(lines) + "\n"

    @router.get("/v1/health/deep")
    def deep_health(request: Request, user_id: str = Depends(current_user_dependency)) -> dict[str, Any]:
        checks = build_deep_health_checks(user_id)
        if not getattr(request.state, "user_is_admin", False):
            # Error details name internal hosts, and the vector point count and
            # queue depth describe every account. People see states, and their
            # own processing counts without any error text.
            checks = {
                name: {key: value for key, value in check.items() if key != "detail"}
                if name == "jobs"
                else {"status": check.get("status")}
                for name, check in checks.items()
            }
        return {
            "status": deep_health_status(checks),
            "uptime_seconds": round(time.time() - start_time, 1),
            "version": config.API_VERSION,
            "revision": source_revision(),
            "checks": checks,
        }

    return router
