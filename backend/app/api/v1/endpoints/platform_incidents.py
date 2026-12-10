from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import (
    require_any_platform_permission,
    require_platform_owner,
    require_platform_permission,
)
from app.core.config import settings
from app.core.rate_limiter import rate_limit
from app.core.security import verify_password
from app.core.telemetry import sanitize_error_message, telemetry
from app.database.session import get_db
from app.models.platform_user import PlatformUser
from app.models.telemetry import (
    AlertRuleConfig,
    PlatformAlert,
    PlatformIncident,
    PlatformIncidentNote,
    PlatformNotification,
    TelemetryErrorEvent,
)
from app.services.access_control_service import AccessControlService
from app.services.email_service import EmailService
from app.services.notification_service import NotificationService
from app.utils.formatters import format_ist_datetime

router = APIRouter()

VALID_INCIDENT_STATUSES = ("Open", "Investigating", "Mitigated", "Resolved")
VALID_SEVERITIES = ("WARNING", "CRITICAL")


class AlertResolveRequest(BaseModel):
    resolution_note: Optional[str] = Field(None, max_length=500)


class AlertRuleUpdateRequest(BaseModel):
    enabled: Optional[bool] = None
    severity: Optional[str] = Field(None, pattern="^(WARNING|CRITICAL)$")
    threshold_value: Optional[float] = Field(None, ge=0.0, le=100000.0)
    evaluation_window_minutes: Optional[int] = Field(None, ge=1, le=1440)
    min_sample_count: Optional[int] = Field(None, ge=1, le=10000)
    consecutive_failures_required: Optional[int] = Field(None, ge=1, le=20)
    cooldown_minutes: Optional[int] = Field(None, ge=1, le=1440)


class IncidentCreateRequest(BaseModel):
    title: str = Field(..., min_length=3, max_length=255)
    severity: str = Field("CRITICAL", pattern="^(WARNING|CRITICAL)$")
    source_alert_id: Optional[int] = None
    assigned_to_id: Optional[int] = None
    root_cause: Optional[str] = Field(None, max_length=1000)


class IncidentUpdateRequest(BaseModel):
    status: Optional[str] = Field(None, pattern="^(Open|Investigating|Mitigated|Resolved)$")
    assigned_to_id: Optional[int] = None
    root_cause: Optional[str] = Field(None, max_length=1000)
    resolution_summary: Optional[str] = Field(None, max_length=1000)


class IncidentNoteCreateRequest(BaseModel):
    note: str = Field(..., min_length=2, max_length=1000)


def _serialize_incident(
    inc: PlatformIncident,
    users_map: Dict[int, PlatformUser],
    alerts_map: Dict[int, PlatformAlert],
) -> Dict[str, Any]:
    end_dt = inc.resolved_at or datetime.now(timezone.utc).replace(tzinfo=None)
    duration_seconds = max(0, int((end_dt - inc.started_at).total_seconds()))
    assignee = users_map.get(inc.assigned_to_id) if inc.assigned_to_id else None
    creator = users_map.get(inc.created_by_id) if inc.created_by_id else None
    src_alert = alerts_map.get(inc.source_alert_id) if inc.source_alert_id else None

    return {
        "id": inc.id,
        "title": inc.title,
        "severity": inc.severity,
        "status": inc.status,
        "source_alert_id": inc.source_alert_id,
        "source_alert_key": src_alert.alert_key if src_alert else None,
        "assigned_to_id": inc.assigned_to_id,
        "assigned_to_name": assignee.full_name if assignee else None,
        "created_by_name": creator.full_name if creator else None,
        "root_cause": inc.root_cause,
        "resolution_summary": inc.resolution_summary,
        "started_at_ist": format_ist_datetime(inc.started_at),
        "acknowledged_at_ist": format_ist_datetime(inc.acknowledged_at) if inc.acknowledged_at else None,
        "resolved_at_ist": format_ist_datetime(inc.resolved_at) if inc.resolved_at else None,
        "duration_seconds": duration_seconds,
    }


@router.post(
    "/alerts/{alert_id}/acknowledge",
    summary="Acknowledge Alert (alerts:acknowledge)",
    dependencies=[Depends(rate_limit(max_requests=30, window_seconds=60))],
)
def acknowledge_alert(
    alert_id: int,
    request: Request,
    plat_user: PlatformUser = Depends(require_platform_permission("alerts:acknowledge")),
    db: Session = Depends(get_db),
):
    alert = db.query(PlatformAlert).filter(PlatformAlert.id == alert_id).first()
    if not alert:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")
    if alert.status == "Resolved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot acknowledge an already resolved alert.",
        )

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    alert.status = "Acknowledged"
    alert.acknowledged_by_id = plat_user.id
    alert.acknowledged_at = now_naive
    AccessControlService.log_audit(
        db,
        action=f"ALERT_ACKNOWLEDGED:{alert.alert_key}",
        user_id=plat_user.id,
        user_email=plat_user.email,
        user_role=plat_user.role,
        ip_address=request.client.host if request.client else None,
        details=f"Alert #{alert.id} acknowledged by {plat_user.email}.",
        business_id=0,
    )
    db.commit()
    return {"id": alert.id, "status": alert.status, "acknowledged_at_ist": format_ist_datetime(now_naive)}


@router.post(
    "/alerts/{alert_id}/resolve",
    summary="Resolve Alert (alerts:resolve)",
    dependencies=[Depends(rate_limit(max_requests=30, window_seconds=60))],
)
def resolve_alert(
    alert_id: int,
    req: AlertResolveRequest,
    request: Request,
    plat_user: PlatformUser = Depends(require_platform_permission("alerts:resolve")),
    db: Session = Depends(get_db),
):
    alert = db.query(PlatformAlert).filter(PlatformAlert.id == alert_id).first()
    if not alert:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    alert.status = "Resolved"
    alert.resolved_by_id = plat_user.id
    alert.resolved_at = now_naive
    alert.resolution_note = sanitize_error_message(req.resolution_note) if req.resolution_note else None
    AccessControlService.log_audit(
        db,
        action=f"ALERT_RESOLVED_MANUAL:{alert.alert_key}",
        user_id=plat_user.id,
        user_email=plat_user.email,
        user_role=plat_user.role,
        ip_address=request.client.host if request.client else None,
        details=f"Alert #{alert.id} resolved by {plat_user.email}.",
        business_id=0,
    )
    NotificationService.notify_recovery(
        db,
        alert_id=alert.id,
        alert_key=alert.alert_key,
        severity=alert.severity,
        title=alert.title,
        sanitized_message=alert.resolution_note or f"Alert #{alert.id} ({alert.alert_key}) manually resolved.",
    )
    db.commit()
    return {"id": alert.id, "status": alert.status, "resolved_at_ist": format_ist_datetime(now_naive)}


@router.get("/alert-rules", summary="List Alert Rule Configurations (alerts:read or Owner)")
def list_alert_rules(
    _plat_user: PlatformUser = Depends(require_any_platform_permission("alerts:read", "logs:read", "alerts:configure")),
    db: Session = Depends(get_db),
):
    telemetry.ensure_default_alert_rules(db)
    rules = db.query(AlertRuleConfig).order_by(AlertRuleConfig.rule_key.asc()).all()
    return [
        {
            "rule_key": r.rule_key,
            "display_name": r.display_name,
            "description": r.description,
            "severity": r.severity,
            "enabled": r.enabled,
            "threshold_value": r.threshold_value,
            "evaluation_window_minutes": r.evaluation_window_minutes,
            "min_sample_count": r.min_sample_count,
            "consecutive_failures_required": r.consecutive_failures_required,
            "cooldown_minutes": r.cooldown_minutes,
            "updated_at_ist": format_ist_datetime(r.updated_at),
        }
        for r in rules
    ]


@router.patch(
    "/alert-rules/{rule_key}",
    summary="Update Alert Rule Configuration (PLATFORM_OWNER only)",
    dependencies=[Depends(rate_limit(max_requests=20, window_seconds=60))],
)
def update_alert_rule(
    rule_key: str,
    req: AlertRuleUpdateRequest,
    request: Request,
    owner: PlatformUser = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    telemetry.ensure_default_alert_rules(db)
    rule = db.query(AlertRuleConfig).filter(AlertRuleConfig.rule_key == rule_key).first()
    if not rule:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert rule not found.")

    changes = {}
    for field in (
        "enabled",
        "severity",
        "threshold_value",
        "evaluation_window_minutes",
        "min_sample_count",
        "consecutive_failures_required",
        "cooldown_minutes",
    ):
        val = getattr(req, field)
        if val is not None and getattr(rule, field) != val:
            changes[field] = {"from": getattr(rule, field), "to": val}
            setattr(rule, field, val)

    rule.updated_by_id = owner.id
    rule.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    AccessControlService.log_audit(
        db,
        action=f"ALERT_RULE_UPDATED:{rule.rule_key}",
        user_id=owner.id,
        user_email=owner.email,
        user_role=owner.role,
        ip_address=request.client.host if request.client else None,
        details=f"Updated alert rule {rule.rule_key}: {changes}",
        business_id=0,
    )
    db.commit()
    return {
        "rule_key": rule.rule_key,
        "enabled": rule.enabled,
        "severity": rule.severity,
        "threshold_value": rule.threshold_value,
        "evaluation_window_minutes": rule.evaluation_window_minutes,
        "min_sample_count": rule.min_sample_count,
        "consecutive_failures_required": rule.consecutive_failures_required,
        "cooldown_minutes": rule.cooldown_minutes,
    }


@router.get("/incidents", summary="List Platform Incidents (alerts:read or logs:read)")
def list_incidents(
    _plat_user: PlatformUser = Depends(require_any_platform_permission("alerts:read", "logs:read")),
    db: Session = Depends(get_db),
):
    incidents = db.query(PlatformIncident).order_by(PlatformIncident.started_at.desc()).all()
    users_map = {u.id: u for u in db.query(PlatformUser).all()}
    alerts_map = {a.id: a for a in db.query(PlatformAlert).all()}
    return [_serialize_incident(inc, users_map, alerts_map) for inc in incidents]


@router.post(
    "/incidents",
    status_code=status.HTTP_201_CREATED,
    summary="Create Incident from Alert or Manually (alerts:acknowledge)",
    dependencies=[Depends(rate_limit(max_requests=20, window_seconds=60))],
)
def create_incident(
    req: IncidentCreateRequest,
    request: Request,
    plat_user: PlatformUser = Depends(require_platform_permission("alerts:acknowledge")),
    db: Session = Depends(get_db),
):
    if req.source_alert_id is not None:
        alert = db.query(PlatformAlert).filter(PlatformAlert.id == req.source_alert_id).first()
        if not alert:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source alert not found.")
        existing = (
            db.query(PlatformIncident)
            .filter(PlatformIncident.source_alert_id == req.source_alert_id)
            .first()
        )
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Incident #{existing.id} already exists for alert #{req.source_alert_id}.",
            )

    if req.assigned_to_id is not None:
        assignee = (
            db.query(PlatformUser)
            .filter(PlatformUser.id == req.assigned_to_id, PlatformUser.is_active == True)
            .first()
        )
        if not assignee:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assigned platform user not found or inactive.")

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    incident = PlatformIncident(
        title=sanitize_error_message(req.title)[:255],
        severity=req.severity,
        status="Open",
        source_alert_id=req.source_alert_id,
        assigned_to_id=req.assigned_to_id,
        created_by_id=plat_user.id,
        root_cause=sanitize_error_message(req.root_cause) if req.root_cause else None,
        started_at=now_naive,
    )
    db.add(incident)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate incident for this alert is not permitted.",
        )

    AccessControlService.log_audit(
        db,
        action="INCIDENT_CREATED",
        user_id=plat_user.id,
        user_email=plat_user.email,
        user_role=plat_user.role,
        ip_address=request.client.host if request.client else None,
        details=f"Incident #{incident.id} created (alert={req.source_alert_id}).",
        business_id=0,
    )
    db.commit()
    users_map = {u.id: u for u in db.query(PlatformUser).all()}
    alerts_map = {a.id: a for a in db.query(PlatformAlert).all()}
    return _serialize_incident(incident, users_map, alerts_map)


@router.get("/incidents/{incident_id}", summary="Get Incident Details, Related Errors & Notes")
def get_incident_detail(
    incident_id: int,
    _plat_user: PlatformUser = Depends(require_any_platform_permission("alerts:read", "logs:read")),
    db: Session = Depends(get_db),
):
    inc = db.query(PlatformIncident).filter(PlatformIncident.id == incident_id).first()
    if not inc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Incident not found.")

    users_map = {u.id: u for u in db.query(PlatformUser).all()}
    alerts_map = {a.id: a for a in db.query(PlatformAlert).all()}
    notes = (
        db.query(PlatformIncidentNote)
        .filter(PlatformIncidentNote.incident_id == incident_id)
        .order_by(PlatformIncidentNote.created_at.asc())
        .all()
    )
    related_errors = (
        db.query(TelemetryErrorEvent)
        .order_by(TelemetryErrorEvent.last_seen_at.desc())
        .limit(5)
        .all()
    )

    detail = _serialize_incident(inc, users_map, alerts_map)
    detail["notes"] = [
        {
            "id": n.id,
            "author_name": users_map[n.author_id].full_name if n.author_id in users_map else "System",
            "note": n.note,
            "created_at_ist": format_ist_datetime(n.created_at),
        }
        for n in notes
    ]
    detail["related_errors"] = [
        {
            "fingerprint": e.fingerprint,
            "error_type": e.error_type,
            "endpoint": e.endpoint,
            "summary": e.sanitized_message,
            "occurrence_count": e.occurrence_count,
            "last_seen_ist": format_ist_datetime(e.last_seen_at),
        }
        for e in related_errors
    ]
    return detail


@router.patch(
    "/incidents/{incident_id}",
    summary="Update Incident Status, Assignment, Root Cause or Resolution",
    dependencies=[Depends(rate_limit(max_requests=30, window_seconds=60))],
)
def update_incident(
    incident_id: int,
    req: IncidentUpdateRequest,
    request: Request,
    plat_user: PlatformUser = Depends(require_platform_permission("alerts:acknowledge")),
    db: Session = Depends(get_db),
):
    if req.status == "Resolved" and not plat_user.has_permission("alerts:resolve"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Missing required platform permission 'alerts:resolve' to resolve incidents.",
        )

    inc = db.query(PlatformIncident).filter(PlatformIncident.id == incident_id).first()
    if not inc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Incident not found.")

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    if req.assigned_to_id is not None:
        assignee = (
            db.query(PlatformUser)
            .filter(PlatformUser.id == req.assigned_to_id, PlatformUser.is_active == True)
            .first()
        )
        if not assignee:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assigned platform user not found.")
        inc.assigned_to_id = req.assigned_to_id

    if req.status is not None:
        inc.status = req.status
        if req.status == "Investigating" and inc.acknowledged_at is None:
            inc.acknowledged_at = now_naive
        if req.status == "Resolved":
            inc.resolved_at = now_naive

    if req.root_cause is not None:
        inc.root_cause = sanitize_error_message(req.root_cause)
    if req.resolution_summary is not None:
        inc.resolution_summary = sanitize_error_message(req.resolution_summary)
    inc.updated_at = now_naive

    AccessControlService.log_audit(
        db,
        action=f"INCIDENT_UPDATED:{inc.status}",
        user_id=plat_user.id,
        user_email=plat_user.email,
        user_role=plat_user.role,
        ip_address=request.client.host if request.client else None,
        details=f"Incident #{inc.id} updated (status={inc.status}, assigned_to={inc.assigned_to_id}).",
        business_id=0,
    )
    if inc.status == "Resolved":
        NotificationService.notify_recovery(
            db,
            alert_id=inc.source_alert_id,
            alert_key=f"INCIDENT_{inc.id}",
            severity=inc.severity,
            title=inc.title,
            sanitized_message=inc.resolution_summary or f"Incident #{inc.id} marked Resolved.",
        )
    db.commit()
    users_map = {u.id: u for u in db.query(PlatformUser).all()}
    alerts_map = {a.id: a for a in db.query(PlatformAlert).all()}
    return _serialize_incident(inc, users_map, alerts_map)


@router.post(
    "/incidents/{incident_id}/notes",
    status_code=status.HTTP_201_CREATED,
    summary="Add Internal Incident Note (alerts:acknowledge)",
    dependencies=[Depends(rate_limit(max_requests=30, window_seconds=60))],
)
def add_incident_note(
    incident_id: int,
    req: IncidentNoteCreateRequest,
    request: Request,
    plat_user: PlatformUser = Depends(require_platform_permission("alerts:acknowledge")),
    db: Session = Depends(get_db),
):
    inc = db.query(PlatformIncident).filter(PlatformIncident.id == incident_id).first()
    if not inc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Incident not found.")

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    note_row = PlatformIncidentNote(
        incident_id=incident_id,
        author_id=plat_user.id,
        note=sanitize_error_message(req.note)[:1000],
        created_at=now_naive,
    )
    db.add(note_row)
    AccessControlService.log_audit(
        db,
        action="INCIDENT_NOTE_ADDED",
        user_id=plat_user.id,
        user_email=plat_user.email,
        user_role=plat_user.role,
        ip_address=request.client.host if request.client else None,
        details=f"Added note to incident #{incident_id}.",
        business_id=0,
    )
    db.commit()
    return {
        "id": note_row.id,
        "author_name": plat_user.full_name,
        "note": note_row.note,
        "created_at_ist": format_ist_datetime(now_naive),
    }


@router.get("/notifications", summary="List Platform Dashboard & Email Notifications")
def list_platform_notifications(
    _plat_user: PlatformUser = Depends(require_any_platform_permission("alerts:read", "logs:read")),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(PlatformNotification)
        .order_by(PlatformNotification.created_at.desc())
        .limit(50)
        .all()
    )
    return [
        {
            "id": n.id,
            "alert_id": n.alert_id,
            "notification_type": n.notification_type,
            "channel": n.channel,
            "recipient": n.recipient,
            "title": n.title,
            "message": n.message,
            "delivery_status": n.delivery_status,
            "failure_reason": n.failure_reason,
            "retry_count": n.retry_count,
            "max_retries": n.max_retries,
            "next_retry_at_ist": format_ist_datetime(n.next_retry_at) if n.next_retry_at else None,
            "created_at_ist": format_ist_datetime(n.created_at),
            "sent_at_ist": format_ist_datetime(n.sent_at) if n.sent_at else None,
        }
        for n in rows
    ]


class NotificationSettingsUpdateRequest(BaseModel):
    email_enabled: Optional[bool] = None
    notify_on_recovery: Optional[bool] = None
    external_monitor_enabled: Optional[bool] = None


class TestEmailRequest(BaseModel):
    to_email: Optional[str] = Field(None, max_length=255)


@router.get("/notifications/settings", summary="Get Simplified Gmail Notification Settings")
def get_notification_settings(
    _plat_user: PlatformUser = Depends(require_any_platform_permission("alerts:read", "logs:read")),
    db: Session = Depends(get_db),
):
    cfg = NotificationService.get_or_create_settings(db)
    smtp_cfg = NotificationService.resolve_smtp_config(db)
    owner_emails = NotificationService.get_effective_recipients(db)
    return {
        "settings": {
            "email_enabled": cfg.email_enabled,
            "notify_on_recovery": cfg.notify_on_recovery,
            "external_monitor_enabled": cfg.external_monitor_enabled,
            "external_monitor_provider": cfg.external_monitor_provider,
            "last_external_check_at_ist": format_ist_datetime(cfg.last_external_check_at) if cfg.last_external_check_at else None,
        },
        "smtp_status": {
            "connected": bool(smtp_cfg["configured"]),
            "sender_email": smtp_cfg["from_email"] or "Not configured",
            "owner_recipients": [EmailService.mask_email(e) for e in owner_emails],
        },
    }


@router.patch(
    "/notifications/settings",
    summary="Update Notification Toggles (PLATFORM_OWNER Only)",
    dependencies=[Depends(rate_limit(max_requests=20, window_seconds=60))],
)
def update_notification_settings(
    req: NotificationSettingsUpdateRequest,
    request: Request,
    owner: PlatformUser = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    cfg = NotificationService.get_or_create_settings(db)
    if req.email_enabled is not None:
        cfg.email_enabled = req.email_enabled
    if req.notify_on_recovery is not None:
        cfg.notify_on_recovery = req.notify_on_recovery
    if req.external_monitor_enabled is not None:
        cfg.external_monitor_enabled = req.external_monitor_enabled
    cfg.updated_by_id = owner.id
    cfg.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    AccessControlService.log_audit(
        db,
        action="NOTIFICATION_SETTINGS_UPDATED",
        user_id=owner.id,
        user_email=owner.email,
        user_role=owner.role,
        ip_address=request.client.host if request.client else None,
        details=f"Owner {owner.email} updated email_enabled={cfg.email_enabled}, notify_on_recovery={cfg.notify_on_recovery}.",
        business_id=0,
    )
    db.commit()
    return {
        "message": "Notification settings updated.",
        "email_enabled": cfg.email_enabled,
        "notify_on_recovery": cfg.notify_on_recovery,
    }


@router.post(
    "/notifications/test",
    summary="Send Test Gmail SMTP Email to Platform Owner (PLATFORM_OWNER Only)",
    dependencies=[Depends(rate_limit(max_requests=10, window_seconds=60))],
)
def send_test_notification_email(
    request: Request,
    req: Optional[TestEmailRequest] = None,
    owner: PlatformUser = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    target = (req.to_email if req and req.to_email else owner.email)
    ok, err, masked_target = NotificationService.send_test_email(db, target)
    AccessControlService.log_audit(
        db,
        action="NOTIFICATION_TEST_EMAIL",
        user_id=owner.id,
        user_email=owner.email,
        user_role=owner.role,
        ip_address=request.client.host if request.client else None,
        details=f"Test email to {masked_target or 'owner'}: {'Delivered' if ok else 'Failed'}",
        business_id=0,
    )
    if not ok:
        raise HTTPException(status_code=502, detail=err or "Gmail SMTP test delivery failed.")
    return {"status": "Delivered", "recipient_masked": masked_target}


@router.post(
    "/notifications/{notification_id}/retry",
    summary="Manually Retry Failed Email Notification (PLATFORM_OWNER Only)",
    dependencies=[Depends(rate_limit(max_requests=20, window_seconds=60))],
)
def retry_notification_email(
    notification_id: int,
    _owner: PlatformUser = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    row = db.query(PlatformNotification).filter(PlatformNotification.id == notification_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Notification not found.")
    if row.channel != "email":
        raise HTTPException(status_code=400, detail="Only email notifications can be retried.")
    row.next_retry_at = datetime.now(timezone.utc).replace(tzinfo=None)
    if row.retry_count >= row.max_retries:
        row.max_retries = row.retry_count + 1
    db.commit()
    processed = NotificationService.process_pending_retries(db)
    db.refresh(row)
    return {"id": row.id, "delivery_status": row.delivery_status, "processed": processed, "failure_reason": row.failure_reason}
