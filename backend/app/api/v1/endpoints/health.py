from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session
from sqlalchemy import text
from app.database.session import get_db, engine, verify_database_integrity
from app.api.deps import require_platform_owner, require_platform_permission
from app.models.platform_user import PlatformUser
from app.core.config import settings
from app.core.cache import cache
from app.core.telemetry import telemetry
from app.schemas.health import HealthResponse
from app.services.backup_service import BackupService
from app.services.access_control_service import access_control_service
from app.utils.formatters import format_ist_datetime

router = APIRouter()


@router.get("/health", response_model=HealthResponse, summary="Minimal Public Health Probe")
def health_check(db: Session = Depends(get_db)):
    """
    Minimal public health probe for uptime/load-balancer checks.
    Runs a lightweight connectivity check without exposing internal schema,
    table counts, or backup storage diagnostics.
    """
    import time
    start_time = time.perf_counter()
    connected = False
    try:
        db.execute(text("SELECT 1;"))
        connected = True
    except Exception:
        connected = False
    latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
    telemetry.record_health_check(
        connected=connected,
        latency_ms=latency_ms,
        status="healthy" if connected else "degraded",
    )

    return HealthResponse(
        status="healthy" if connected else "degraded",
        project=settings.PROJECT_NAME,
        version=settings.VERSION,
        environment=settings.ENVIRONMENT,
        timestamp_ist=format_ist_datetime(),
        database={
            "connected": connected,
            "latency_ms": latency_ms,
        },
        details={
            "timezone": settings.TIMEZONE,
        }
    )


@router.get("/health/db", summary="Detailed Database & Backup Diagnostics (Platform health:read)")
def detailed_db_diagnostics(
    db: Session = Depends(get_db),
    _plat_user: PlatformUser = Depends(require_platform_permission("health:read")),
):
    """
    In-depth diagnostic telemetry for database administrators:
    - Integrity verification
    - Latency (ms)
    - WAL checkpoint status
    - Encrypted backup inventory & retention status
    - Table-by-table record counts
    """
    db_diag = verify_database_integrity(db)
    backup_health = BackupService.get_backup_health_status()
    all_backups = BackupService.list_backups()

    # Table record statistics
    table_stats = {}
    try:
        if db_diag["dialect"] == "sqlite":
            tables = [r[0] for r in db.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';")).fetchall()]
            for t in sorted(tables):
                table_stats[t] = db.execute(text(f'SELECT COUNT(*) FROM "{t}"')).scalar()
    except Exception as e:
        table_stats["error"] = str(e)

    return {
        "status": "healthy" if db_diag["connected"] and db_diag["integrity"] == "ok" else "warning",
        "timestamp_ist": format_ist_datetime(),
        "database": db_diag,
        "table_record_counts": table_stats,
        "backup_health": backup_health,
        "recent_backups": all_backups[:5],
        "cache_telemetry": cache.get_stats(),
    }


@router.post("/health/db/backup/trigger", summary="Manually Trigger Encrypted Backup (PLATFORM_OWNER Only)")
def trigger_manual_backup(
    request: Request,
    db: Session = Depends(get_db),
    owner: PlatformUser = Depends(require_platform_owner),
):
    """
    Triggers an immediate atomic online encrypted backup with AES-256-GCM
    and returns verified manifest and sandbox test results.
    """
    try:
        manifest = BackupService.create_encrypted_backup(backup_type="MANUAL_API_TRIGGER")
        sandbox_test = BackupService.verify_backup_in_sandbox(manifest["backup_id"])
        access_control_service.log_audit(
            db=db,
            action="PLATFORM_BACKUP_TRIGGERED",
            user_email=owner.email,
            user_role=owner.role,
            ip_address=request.client.host if request.client else "unknown",
            details=f"Triggered encrypted backup {manifest['backup_id']}.",
            business_id=0,
        )
        return {
            "status": "SUCCESS",
            "message": f"Encrypted backup {manifest['backup_id']} created and verified.",
            "manifest": manifest,
            "sandbox_verification": sandbox_test,
        }
    except Exception as e:
        try:
            from app.core.telemetry import sanitize_error_message
            from app.services.notification_service import NotificationService
            NotificationService.notify_event_async(
                notification_type="BACKUP",
                event_key="manual_backup_failed",
                severity="CRITICAL",
                title="Manual Encrypted Backup Failed",
                sanitized_message=sanitize_error_message(f"Backup trigger failed: {type(e).__name__}"),
            )
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=f"Backup generation failed: {str(e)}")


@router.post("/health/db/backup/{backup_id}/verify", summary="Run Sandbox Restore Verification on Backup (backups:verify)")
def verify_backup_restore(
    backup_id: str,
    _plat_user: PlatformUser = Depends(require_platform_permission("backups:verify")),
):
    """Decrypts an encrypted backup in an isolated sandbox and verifies integrity & table counts."""
    try:
        return BackupService.verify_backup_in_sandbox(backup_id)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Backup verification failed: {str(e)}")


@router.get("/health/db/recovery-points", summary="List Encrypted Point-In-Time Recovery Points (PLATFORM_OWNER Only)")
def list_recovery_points(_owner: PlatformUser = Depends(require_platform_owner)):
    """Lists all available encrypted backups and PITR checkpoints."""
    return {
        "backup_health": BackupService.get_backup_health_status(),
        "recovery_points": BackupService.list_backups(),
    }


@router.post("/health/db/pitr-restore", summary="Point-In-Time Recovery to Staging (PLATFORM_OWNER Only)")
def restore_to_point_in_time(
    request: Request,
    target_timestamp_utc: Optional[str] = Query(default=None, description="ISO UTC timestamp (e.g. 2026-11-26T08:00:00Z)"),
    db: Session = Depends(get_db),
    owner: PlatformUser = Depends(require_platform_owner),
):
    """Restores the latest verified encrypted backup at or before the target UTC timestamp to a staging file."""
    try:
        res = BackupService.restore_to_point_in_time(target_timestamp_utc=target_timestamp_utc)
        access_control_service.log_audit(
            db=db,
            action="PLATFORM_PITR_RESTORED",
            user_email=owner.email,
            user_role=owner.role,
            ip_address=request.client.host if request.client else "unknown",
            details=f"Restored backup {res.get('restored_backup_id')} to staging.",
            business_id=0,
        )
        return res
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"PITR restore failed: {str(e)}")
