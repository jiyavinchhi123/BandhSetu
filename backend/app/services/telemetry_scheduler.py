import asyncio
import logging
import os
import time
from typing import Optional

from app.core.config import settings
from app.core.telemetry import telemetry
from app.database.session import SessionLocal
from app.services.notification_service import NotificationService

logger = logging.getLogger("bandhsetu.telemetry_scheduler")

_scheduler_task: Optional[asyncio.Task] = None


async def _telemetry_loop() -> None:
    last_alert_eval = 0.0
    last_prune = 0.0
    interval = max(5, int(settings.TELEMETRY_FLUSH_INTERVAL_SECONDS))

    while True:
        try:
            await asyncio.sleep(interval)
            await asyncio.to_thread(telemetry.flush_to_db)

            now = time.monotonic()
            if now - last_alert_eval >= 60.0:
                last_alert_eval = now
                def _run_alerts():
                    db = SessionLocal()
                    try:
                        if telemetry.acquire_evaluator_lease(db):
                            telemetry.evaluate_alerts(db)
                            NotificationService.process_pending_retries(db)
                    finally:
                        db.close()
                await asyncio.to_thread(_run_alerts)

            if now - last_prune >= 3600.0:
                last_prune = now
                def _run_prune():
                    db = SessionLocal()
                    try:
                        telemetry.prune_old_telemetry(db)
                    finally:
                        db.close()
                await asyncio.to_thread(_run_prune)

        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning(f"Telemetry scheduler iteration notice: {exc}")


def start_telemetry_scheduler() -> None:
    global _scheduler_task
    if os.environ.get("TESTING") == "1":
        return
    if _scheduler_task is None or _scheduler_task.done():
        _scheduler_task = asyncio.create_task(_telemetry_loop())


def stop_telemetry_scheduler() -> None:
    global _scheduler_task
    if _scheduler_task and not _scheduler_task.done():
        _scheduler_task.cancel()
        _scheduler_task = None
