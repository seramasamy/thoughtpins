"""Unified server entry point for FastAPI and optional Telegram polling.

Usage:
    python -m thoughtpins.server              # API, plus bot when enabled
    python -m thoughtpins.server --api-only   # API only
    python -m thoughtpins.server --bot-only   # Telegram bot only
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable

import uvicorn
from loguru import logger

from thoughtpins.backup import create_backup
from thoughtpins.branding import print_banner
from thoughtpins.config import config
from thoughtpins.logging_config import setup_logging
from thoughtpins.startup_recovery import recover_orphaned_entries as _recover_orphaned_entries
from thoughtpins.store import get_engine, init_db

# Railway restarts a crashed service only ten times, in quick succession. After a
# platform restart the database can take longer than that to accept connections.
DATABASE_WAIT_SECONDS = 300.0


def _file_backups_enabled() -> bool:
    """Whether the daily ZIP of local stores protects anything here.

    It copies the local data, vault and vector folders. A shared deployment
    keeps its records in PostgreSQL and rebuilds the container on every deploy,
    so the archive would hold no database rows, would not survive a redeploy,
    and would only keep copies of users' exports that account deletion cannot
    reach. Database backups there belong to the database host.
    """
    return not config.is_shared_deployment()


def _start_backup_thread() -> None:
    """Start a daemon thread that performs daily backups."""

    def backup_loop() -> None:
        while True:
            time.sleep(3600)
            try:
                _daily_backup()
            except Exception as e:
                # Type only: an OSError names its file, and vault files are note titles.
                logger.warning("Backup failed ({})", type(e).__name__)

    thread = threading.Thread(target=backup_loop, daemon=True, name="backup")
    thread.start()
    logger.info("Daily backup thread started")


def _daily_backup() -> None:
    """Create a timestamped ZIP backup if the last backup is older than 24 hours."""
    backup_dir = config.resolve_path("./backups")
    marker = backup_dir / ".last_backup"

    if marker.exists():
        try:
            last_ts = float(marker.read_text().strip())
            if time.time() - last_ts < 86400:
                return
        except (OSError, ValueError):
            logger.debug("Daily backup marker was unreadable; creating a fresh backup")

    info = create_backup(label="daily", keep=14)
    size_mb = info.size_bytes / (1024 * 1024)
    logger.info("Backup created: {} ({:.1f} MB)", info.path.name, size_mb)


def wait_for_database(
    timeout: float = DATABASE_WAIT_SECONDS,
    *,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Wait for the database to accept connections instead of exiting at once."""
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    deadline = clock() + timeout
    delay = 1.0
    while True:
        try:
            with get_engine().connect() as connection:
                connection.execute(text("SELECT 1"))
            return
        except OperationalError as exc:
            if clock() + delay > deadline:
                raise
            logger.warning("Database not reachable yet ({}); retrying in {:.0f}s", type(exc).__name__, delay)
            sleep(delay)
            delay = min(delay * 2, 30.0)


def run_api(host: str = "127.0.0.1", port: int = 8420) -> None:
    """Start the FastAPI server via uvicorn."""
    logger.info("Starting FastAPI on {}:{}", host, port)
    uvicorn.run(
        "thoughtpins.api:app",
        host=host,
        port=port,
        log_level=config.LOG_LEVEL.lower(),
        # Keep the logging setup_logging installed: uvicorn's own config would
        # give its loggers handlers that bypass the redaction and the patcher.
        log_config=None,
        reload=False,
        timeout_keep_alive=120,
    )


def run_bot() -> None:
    """Start the Telegram bot polling loop."""
    problems = config.validate_telegram_startup()
    if problems:
        raise RuntimeError("Telegram startup validation failed: " + "; ".join(problems))

    from telegram import Update

    from thoughtpins.bot.telegram_app import build_application

    logger.info("Starting Telegram bot")
    app = build_application()
    logger.info("Bot polling started")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


def main() -> None:
    setup_logging()

    api_only = "--api-only" in sys.argv
    bot_only = "--bot-only" in sys.argv

    print_banner(config.API_VERSION)
    logger.info("Thought Pins Server v{}", config.API_VERSION)

    logger.info("Initializing database")
    init_db()
    wait_for_database()

    from thoughtpins.users import get_or_create_default_user

    default_user = get_or_create_default_user()
    logger.info("Default user ready: {}", default_user.id)

    if config.RUN_STARTUP_RECOVERY:
        _recover_orphaned_entries()
    if _file_backups_enabled():
        _start_backup_thread()
    else:
        logger.info("Daily file backup is off on a shared deployment")

    if api_only:
        run_api(config.API_HOST, config.API_PORT)
    elif bot_only:
        run_bot()
    elif not config.ENABLE_TELEGRAM_BOT:
        run_api(config.API_HOST, config.API_PORT)
    else:
        api_thread = threading.Thread(
            target=run_api,
            args=(config.API_HOST, config.API_PORT),
            daemon=True,
            name="fastapi",
        )
        api_thread.start()
        logger.info("FastAPI thread started on {}:{}", config.API_HOST, config.API_PORT)
        run_bot()


if __name__ == "__main__":
    main()
