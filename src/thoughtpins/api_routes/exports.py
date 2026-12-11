"""Reports, graph projections, and portable-vault export routes."""

from __future__ import annotations

import shutil
import tempfile
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from loguru import logger
from starlette.background import BackgroundTask

from thoughtpins.api_contracts.common import INTERNAL_ERROR_MESSAGE
from thoughtpins.audit import record_audit_event
from thoughtpins.config import config
from thoughtpins.obsidian.exporter import ObsidianExporter
from thoughtpins.reports.generator import ReportGenerator
from thoughtpins.reports.graph_visuals import export_all_graphs
from thoughtpins.store import get_session

EXPORT_PREFIX = "thoughtpins-vault-"
ABANDONED_EXPORT_SECONDS = 3_600


def _remove_abandoned_exports() -> None:
    """Remove exports whose download was abandoned: its clean-up task never ran."""
    cutoff = time.time() - ABANDONED_EXPORT_SECONDS
    for leftover in Path(tempfile.gettempdir()).glob(f"{EXPORT_PREFIX}*"):
        try:
            if leftover.is_dir() and leftover.stat().st_mtime < cutoff:
                shutil.rmtree(leftover, ignore_errors=True)
        except OSError:
            continue


def create_exports_router(*, current_user_dependency: Callable[..., str]) -> APIRouter:
    router = APIRouter()

    @router.get("/report")
    @router.get("/v1/reports")
    def report(
        type: str = Query("weekly", max_length=64, description="daily, weekly, monthly, person, place, or topic"),
        query: str = Query("", max_length=255, description="Name or topic for person/place/topic reports"),
        user_id: str = Depends(current_user_dependency),
    ) -> dict[str, Any]:
        session = get_session()
        try:
            generator = ReportGenerator(session, user_id=user_id)
            markdown = generator.generate_markdown(type, query or type)
            # Per-user directory, not the shared root: two users asking for
            # the same report type produced the same filename, and the second
            # write replaced the first user's file with the second user's
            # content. The response returns the markdown either way; the file
            # is a per-account convenience copy.
            # On a shared deployment the copy is not written: every distinct
            # query would leave a file on the service's disk, without limit.
            if not config.is_shared_deployment():
                reports_dir = config.reports_path() / user_id
                reports_dir.mkdir(parents=True, exist_ok=True)
                safe_name = f"{type}_{query}" if query else type
                safe_name = "".join(char if char.isalnum() or char in {"-", "_", "."} else "_" for char in safe_name)
                report_path = reports_dir / f"{safe_name[:180]}.md"
                report_path.write_text(markdown, encoding="utf-8")

            return {
                "report_type": type,
                "query": query,
                "markdown": markdown,
            }
        finally:
            session.close()

    @router.get("/graph")
    @router.get("/v1/graph")
    def graph(user_id: str = Depends(current_user_dependency)) -> dict[str, Any]:
        try:
            results = export_all_graphs(user_id=user_id)
            return {
                "status": "ok",
                "formats": sorted(results),
            }
        except Exception as exc:
            logger.exception("Graph export failed")
            raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE) from exc

    @router.post("/export")
    @router.post("/v1/export/obsidian")
    @router.post("/v1/export/vault")
    def export_obsidian(
        package_zip: bool = Query(False, alias="zip"),
        obsidian_defaults: bool = Query(False),
        incremental: bool = Query(False, description="Preserve user-edited files in the server-side vault projection."),
        conflict_policy: Literal["preserve", "overwrite"] = Query("preserve"),
        user_id: str = Depends(current_user_dependency),
    ) -> dict[str, Any]:
        session = get_session()
        try:
            exporter = ObsidianExporter(session, user_id=user_id)
            stats = exporter.export_all(
                package_zip=package_zip,
                obsidian_defaults=obsidian_defaults,
                incremental=incremental,
                conflict_policy=conflict_policy,
            )
            validation = exporter.validation_result.as_dict() if exporter.validation_result else None
            return {
                "status": "ok" if not validation or validation.get("ok") else "validation_failed",
                "format": "obsidian_compatible_vault",
                "stats": {key: value for key, value in stats.items() if key != "zip_path"},
                "validation": validation,
            }
        finally:
            session.close()

    @router.get(
        "/v1/export/vault/download",
        response_class=FileResponse,
        summary="Download an Obsidian-compatible vault",
    )
    def download_obsidian_vault(
        obsidian_defaults: bool = Query(True),
        user_id: str = Depends(current_user_dependency),
    ) -> FileResponse:
        # Built in a private temporary directory, not the shared vault root, and
        # removed once sent: the export holds decrypted notes and originals.
        _remove_abandoned_exports()
        staging = Path(tempfile.mkdtemp(prefix=EXPORT_PREFIX))
        session = get_session()
        try:
            exporter = ObsidianExporter(session, user_id=user_id, vault_path=staging)
            stats = exporter.export_all(package_zip=True, obsidian_defaults=obsidian_defaults)
            validation = exporter.validation_result
            if validation and not validation.ok:
                raise HTTPException(status_code=500, detail="Vault validation failed; download was not released")
            zip_path = Path(str(stats["zip_path"]))
            record_audit_event(
                session,
                user_id=user_id,
                action="vault.exported",
                metadata={"vault_files": stats.get("vault_files", 0), "obsidian_defaults": obsidian_defaults},
            )
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        finally:
            session.close()
        shutil.rmtree(staging / user_id, ignore_errors=True)
        return FileResponse(
            path=zip_path,
            media_type="application/zip",
            filename=f"thought-pins-vault-{datetime.now(timezone.utc).date().isoformat()}.zip",
            headers={"Cache-Control": "private, no-store"},
            background=BackgroundTask(shutil.rmtree, staging, ignore_errors=True),
        )

    return router
