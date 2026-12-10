import json
import math
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import (
    require_any_platform_permission,
    require_platform_developer,
    require_platform_permission,
)
from app.core.config import settings
from app.core.telemetry import telemetry
from app.services.notification_service import NotificationService
from app.database.session import get_db
from app.models.company import Company
from app.models.platform_session import PlatformSession
from app.models.platform_user import PlatformUser
from app.models.telemetry import (
    PlatformAlert,
    TelemetryErrorEvent,
    TelemetryHealthCheck,
    TelemetryMetricBucket,
)
from app.models.user import User
from app.services.backup_service import BackupService
from app.utils.formatters import format_ist_datetime

router = APIRouter()

RANGE_DELTAS = {
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}


def _compute_p95(samples: List[float]) -> Optional[float]:
    """Return p95 latency in ms only when at least 20 samples exist; otherwise None."""
    if len(samples) < 20:
        return None
    sorted_s = sorted(samples)
    idx = max(0, min(len(sorted_s) - 1, math.ceil(0.95 * len(sorted_s)) - 1))
    return round(float(sorted_s[idx]), 2)


@router.get("/overview", summary="Platform Overview Metrics (Authenticated Platform Users)")
def get_platform_overview(
    _plat_user: PlatformUser = Depends(require_platform_developer),
    db: Session = Depends(get_db),
):
    """High-level system status, availability, error count, active counts, and persistent alerts."""
    snap = telemetry.get_snapshot()

    db_connected = False
    try:
        db.execute(text("SELECT 1;"))
        db_connected = True
    except Exception:
        db_connected = False

    active_platform_users = (
        db.query(PlatformSession)
        .filter(PlatformSession.is_active == True)
        .distinct(PlatformSession.platform_user_id)
        .count()
    )

    active_companies = (
        db.query(Company)
        .filter(Company.status.in_(["Active", "ACTIVE"]), Company.is_deleted == False)
        .count()
    )

    active_statuses = ("Active", "Triggered", "Acknowledged", "Reopened")
    backup_health = BackupService.get_backup_health_status()
    active_alerts = (
        db.query(PlatformAlert)
        .filter(PlatformAlert.status.in_(active_statuses))
        .order_by(PlatformAlert.triggered_at.desc())
        .limit(10)
        .all()
    )

    critical_alerts = []
    if not db_connected:
        critical_alerts.append(
            {
                "severity": "CRITICAL",
                "title": "Database connectivity check failed",
                "timestamp_ist": format_ist_datetime(),
            }
        )
    for alert in active_alerts:
        critical_alerts.append(
            {
                "severity": alert.severity,
                "title": alert.title,
                "timestamp_ist": format_ist_datetime(alert.last_seen_at),
            }
        )
    if backup_health.get("alert"):
        critical_alerts.append(
            {
                "severity": "WARNING",
                "title": backup_health.get("alert_message") or "Backup SLA alert",
                "timestamp_ist": format_ist_datetime(),
            }
        )
    for err in snap["recent_errors"][:3]:
        if err["severity"] == "CRITICAL":
            critical_alerts.append(
                {
                    "severity": "CRITICAL",
                    "title": f"{err['endpoint']} ({err['status_code']})",
                    "timestamp_ist": err["timestamp_ist"],
                }
            )

    has_critical_alert = any(a.severity == "CRITICAL" for a in active_alerts)
    system_status = (
        "Degraded"
        if (not db_connected or has_critical_alert)
        else (
            "Warning"
            if (backup_health.get("alert") or snap["error_count"] > 0 or len(active_alerts) > 0)
            else "Operational"
        )
    )

    return {
        "system_status": system_status,
        "api_availability_pct": snap["availability_pct"],
        "avg_response_time_ms": snap["avg_response_time_ms"],
        "error_count": snap["error_count"],
        "active_platform_users": active_platform_users,
        "active_companies": active_companies,
        "recent_critical_alerts": critical_alerts[:10],
        "timestamp_ist": format_ist_datetime(),
    }


@router.get("/health", summary="Platform System Health (health:read)")
def get_platform_system_health(
    _plat_user: PlatformUser = Depends(require_platform_permission("health:read")),
    db: Session = Depends(get_db),
):
    """Returns backend status, DB connectivity & latency, server uptime, internal health check history, and incidents."""
    start = time.perf_counter()
    db_connected = False
    try:
        db.execute(text("SELECT 1;"))
        db_connected = True
    except Exception:
        db_connected = False
    db_latency_ms = round((time.perf_counter() - start) * 1000, 2)

    snap = telemetry.get_snapshot()
    backup_health = BackupService.get_backup_health_status()

    cutoff_24h = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=24)
    checks_24h = (
        db.query(TelemetryHealthCheck)
        .filter(TelemetryHealthCheck.checked_at >= cutoff_24h)
        .all()
    )
    total_checks = len(checks_24h)
    healthy_checks = sum(1 for c in checks_24h if c.status == "healthy" and c.db_connected)
    failed_checks = total_checks - healthy_checks
    internal_avail = (
        round((healthy_checks / total_checks) * 100.0, 2) if total_checks > 0 else None
    )

    incidents = []
    if backup_health.get("alert"):
        incidents.append(
            {
                "severity": "WARNING",
                "service": "Encrypted Backup Service",
                "message": backup_health.get("alert_message"),
                "timestamp_ist": format_ist_datetime(),
            }
        )
    for err in snap["recent_errors"][:5]:
        if err["severity"] == "CRITICAL":
            incidents.append(
                {
                    "severity": "CRITICAL",
                    "service": err["endpoint"],
                    "message": err["summary"],
                    "timestamp_ist": err["timestamp_ist"],
                }
            )

    notif_cfg = NotificationService.get_or_create_settings(db)
    ext_enabled = bool(notif_cfg.external_monitor_enabled)
    return {
        "backend_status": "Healthy",
        "database_connected": db_connected,
        "database_latency_ms": db_latency_ms,
        "server_uptime_seconds": snap["uptime_seconds"],
        "last_successful_health_check_ist": snap["last_health_check_ist"],
        "backup_status": backup_health.get("status"),
        "recent_incidents": incidents,
        "internal_checks_last_24h": {
            "total": total_checks,
            "healthy": healthy_checks,
            "failed": failed_checks,
            "internal_availability_pct": internal_avail,
        },
        "external_monitor_configured": ext_enabled,
        "external_monitor_provider": notif_cfg.external_monitor_provider if ext_enabled else None,
        "last_external_check_at_ist": format_ist_datetime(notif_cfg.last_external_check_at) if notif_cfg.last_external_check_at else None,
        "monitoring_note": (
            f"External uptime monitoring active via {notif_cfg.external_monitor_provider}."
            if ext_enabled
            else "Internal check history only; configure the GitHub Actions uptime monitor or an external probe against GET /api/v1/health."
        ),
    }


@router.post("/external-heartbeat", summary="Record External Uptime Monitor Heartbeat")
def record_external_monitor_heartbeat(
    x_uptime_secret: Optional[str] = Header(None, alias="X-Uptime-Secret"),
    db: Session = Depends(get_db),
):
    """Allows an external uptime monitor (e.g., GitHub Actions) to record its latest probe timestamp."""
    expected = (settings.EXTERNAL_MONITOR_SECRET or "").strip()
    if not expected or x_uptime_secret != expected:
        raise HTTPException(status_code=403, detail="Invalid or unconfigured external monitor secret.")
    cfg = NotificationService.get_or_create_settings(db)
    cfg.external_monitor_enabled = True
    cfg.last_external_check_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    return {"status": "recorded", "last_external_check_at_ist": format_ist_datetime(cfg.last_external_check_at)}


@router.get("/performance", summary="API Performance Telemetry & History (health:read)")
def get_platform_api_performance(
    range: str = Query("24h", pattern="^(1h|24h|7d|30d)$"),
    _plat_user: PlatformUser = Depends(require_platform_permission("health:read")),
    db: Session = Depends(get_db),
):
    """Returns historical & live-merged request counts, avg/p95 latency, slow endpoints, error rate, and time series."""
    delta = RANGE_DELTAS.get(range, timedelta(hours=24))
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - delta

    rows = (
        db.query(TelemetryMetricBucket)
        .filter(TelemetryMetricBucket.bucket_start >= cutoff)
        .order_by(TelemetryMetricBucket.bucket_start.asc())
        .all()
    )

    # Merge persisted rows across all instance_ids + any unflushed in-memory buckets
    combined_entries: List[Dict[str, Any]] = []
    for r in rows:
        try:
            samples = json.loads(r.latency_samples_json or "[]")
        except Exception:
            samples = []
        combined_entries.append(
            {
                "bucket_start": r.bucket_start,
                "endpoint": r.endpoint,
                "request_count": r.request_count,
                "total_latency_ms": r.total_latency_ms,
                "max_latency_ms": r.max_latency_ms,
                "latency_samples": samples,
                "status_2xx": r.status_2xx,
                "status_3xx": r.status_3xx,
                "status_4xx": r.status_4xx,
                "status_5xx": r.status_5xx,
            }
        )

    pending = telemetry.get_pending_buffers_copy()["buckets"]
    for pb in pending:
        if pb["bucket_start"] >= cutoff:
            combined_entries.append(pb)

    total_req = 0
    total_lat = 0.0
    status_dist = {"2xx": 0, "3xx": 0, "4xx": 0, "5xx": 0}
    all_samples: List[float] = []
    bucket_agg: Dict[datetime, Dict[str, Any]] = {}
    ep_agg: Dict[str, Dict[str, Any]] = {}

    for item in combined_entries:
        rc = item["request_count"]
        tl = item["total_latency_ms"]
        total_req += rc
        total_lat += tl
        status_dist["2xx"] += item["status_2xx"]
        status_dist["3xx"] += item["status_3xx"]
        status_dist["4xx"] += item["status_4xx"]
        status_dist["5xx"] += item["status_5xx"]
        all_samples.extend(item.get("latency_samples", []))

        bs = item["bucket_start"]
        ba = bucket_agg.setdefault(
            bs,
            {
                "bucket_start": bs,
                "request_count": 0,
                "total_latency_ms": 0.0,
                "errors_4xx": 0,
                "errors_5xx": 0,
            },
        )
        ba["request_count"] += rc
        ba["total_latency_ms"] += tl
        ba["errors_4xx"] += item["status_4xx"]
        ba["errors_5xx"] += item["status_5xx"]

        ep_name = item["endpoint"]
        ea = ep_agg.setdefault(
            ep_name,
            {"request_count": 0, "total_latency_ms": 0.0, "max_latency_ms": 0.0, "errors_5xx": 0},
        )
        ea["request_count"] += rc
        ea["total_latency_ms"] += tl
        if item["max_latency_ms"] > ea["max_latency_ms"]:
            ea["max_latency_ms"] = item["max_latency_ms"]
        ea["errors_5xx"] += item["status_5xx"]

    avg_latency = round(total_lat / total_req, 2) if total_req > 0 else 0.0
    error_rate = round((status_dist["5xx"] / total_req) * 100, 2) if total_req > 0 else 0.0
    p95_latency = _compute_p95(all_samples)

    time_series = []
    for bs in sorted(bucket_agg.keys()):
        b = bucket_agg[bs]
        b_rc = b["request_count"]
        time_series.append(
            {
                "bucket_start_ist": format_ist_datetime(bs),
                "request_count": b_rc,
                "avg_latency_ms": round(b["total_latency_ms"] / b_rc, 2) if b_rc > 0 else 0.0,
                "errors_4xx": b["errors_4xx"],
                "errors_5xx": b["errors_5xx"],
            }
        )

    slow_endpoints = []
    for ep_name, ea in ep_agg.items():
        if ea["request_count"] > 0:
            avg_v = round(ea["total_latency_ms"] / ea["request_count"], 2)
            max_v = round(ea["max_latency_ms"], 2)
            slow_endpoints.append(
                {
                    "endpoint": ep_name,
                    "request_count": ea["request_count"],
                    "avg_ms": avg_v,
                    "max_ms": max_v,
                    "error_count": ea["errors_5xx"],
                    "avg_latency_ms": avg_v,
                    "max_latency_ms": max_v,
                    "errors_5xx": ea["errors_5xx"],
                }
            )
    slow_endpoints.sort(key=lambda x: x["avg_ms"], reverse=True)

    return {
        "range": range,
        "request_count": total_req,
        "avg_response_time_ms": avg_latency,
        "p95_response_time_ms": p95_latency,
        "error_rate_pct": error_rate,
        "total_4xx": status_dist["4xx"],
        "total_5xx": status_dist["5xx"],
        "status_distribution": status_dist,
        "slow_endpoints": slow_endpoints[:10],
        "time_series": time_series,
    }


@router.get("/errors", summary="Grouped Redacted Error Monitoring (logs:read)")
def get_platform_errors(
    _plat_user: PlatformUser = Depends(require_platform_permission("logs:read")),
    db: Session = Depends(get_db),
):
    """Returns grouped, sanitized application errors from persistent storage merged with live buffer."""
    snap = telemetry.get_snapshot()
    db_rows = (
        db.query(TelemetryErrorEvent)
        .order_by(TelemetryErrorEvent.last_seen_at.desc())
        .limit(50)
        .all()
    )

    merged: Dict[str, Dict[str, Any]] = {}
    for row in db_rows:
        merged[row.fingerprint] = {
            "fingerprint": row.fingerprint,
            "error_type": row.error_type,
            "summary": row.sanitized_message,
            "endpoint": row.endpoint,
            "status_code": row.http_status,
            "severity": "CRITICAL" if row.http_status >= 500 else "WARNING",
            "request_id": row.last_trace_id or "n/a",
            "trace_id": row.last_trace_id or "n/a",
            "occurrence_count": row.occurrence_count,
            "first_seen_ist": format_ist_datetime(row.first_seen_at),
            "last_seen_ist": format_ist_datetime(row.last_seen_at),
            "timestamp_ist": format_ist_datetime(row.last_seen_at),
            "_sort_dt": row.last_seen_at,
        }

    for pe in telemetry.get_pending_buffers_copy()["errors"]:
        fp = pe["fingerprint"]
        if fp in merged:
            merged[fp]["occurrence_count"] += pe["occurrence_count"]
            if pe["last_seen_at"] > merged[fp]["_sort_dt"]:
                merged[fp]["_sort_dt"] = pe["last_seen_at"]
                merged[fp]["last_seen_ist"] = format_ist_datetime(pe["last_seen_at"])
                merged[fp]["timestamp_ist"] = merged[fp]["last_seen_ist"]
                merged[fp]["trace_id"] = pe["last_trace_id"]
                merged[fp]["request_id"] = pe["last_trace_id"]
                merged[fp]["summary"] = pe["sanitized_message"]
        else:
            merged[fp] = {
                "fingerprint": fp,
                "error_type": pe["error_type"],
                "summary": pe["sanitized_message"],
                "endpoint": pe["endpoint"],
                "status_code": pe["http_status"],
                "severity": "CRITICAL" if pe["http_status"] >= 500 else "WARNING",
                "request_id": pe["last_trace_id"] or "n/a",
                "trace_id": pe["last_trace_id"] or "n/a",
                "occurrence_count": pe["occurrence_count"],
                "first_seen_ist": format_ist_datetime(pe["first_seen_at"]),
                "last_seen_ist": format_ist_datetime(pe["last_seen_at"]),
                "timestamp_ist": format_ist_datetime(pe["last_seen_at"]),
                "_sort_dt": pe["last_seen_at"],
            }

    errors_list = sorted(merged.values(), key=lambda x: x["_sort_dt"], reverse=True)
    for item in errors_list:
        item.pop("_sort_dt", None)

    return {
        "total_5xx": snap["error_count"],
        "total_4xx": snap["warning_count"],
        "errors": errors_list[:50],
    }


@router.get("/alerts", summary="Operational Alert History (alerts:read or logs:read)")
def get_platform_alerts(
    _plat_user: PlatformUser = Depends(require_any_platform_permission("alerts:read", "logs:read")),
    db: Session = Depends(get_db),
):
    """Returns active (Triggered/Acknowledged/Reopened) and resolved persistent operational alerts."""
    active_statuses = ("Active", "Triggered", "Acknowledged", "Reopened")
    active = (
        db.query(PlatformAlert)
        .filter(PlatformAlert.status.in_(active_statuses))
        .order_by(PlatformAlert.triggered_at.desc())
        .all()
    )
    resolved = (
        db.query(PlatformAlert)
        .filter(PlatformAlert.status == "Resolved")
        .order_by(PlatformAlert.resolved_at.desc())
        .limit(30)
        .all()
    )

    users_by_id = {u.id: u.full_name for u in db.query(PlatformUser.id, PlatformUser.full_name).all()}

    def _serialize(a: PlatformAlert) -> Dict[str, Any]:
        return {
            "id": a.id,
            "alert_key": a.alert_key,
            "severity": a.severity,
            "status": a.status,
            "title": a.title,
            "message": a.message,
            "metric_value": a.metric_value,
            "threshold_value": a.threshold_value,
            "occurrence_count": a.occurrence_count or 1,
            "reopened_count": a.reopened_count or 0,
            "acknowledged_by": users_by_id.get(a.acknowledged_by_id) if a.acknowledged_by_id else None,
            "acknowledged_at_ist": format_ist_datetime(a.acknowledged_at) if a.acknowledged_at else None,
            "resolution_note": a.resolution_note,
            "related_trace_id": a.related_trace_id,
            "related_error_fingerprint": a.related_error_fingerprint,
            "triggered_at_ist": format_ist_datetime(a.triggered_at),
            "last_seen_at_ist": format_ist_datetime(a.last_seen_at),
            "resolved_at_ist": format_ist_datetime(a.resolved_at) if a.resolved_at else None,
        }

    return {
        "active_alerts": [_serialize(a) for a in active],
        "resolved_alerts": [_serialize(a) for a in resolved],
    }


@router.get("/usage", summary="Aggregated Platform Usage Analytics (companies:metadata)")
def get_platform_usage_analytics(
    _plat_user: PlatformUser = Depends(require_platform_permission("companies:metadata")),
    db: Session = Depends(get_db),
):
    """Returns platform-wide aggregated DAU/WAU/MAU, active companies, top features, and peak periods (zero PII)."""
    now_utc = datetime.utcnow()
    dau = db.query(User).filter(User.last_login_at >= now_utc - timedelta(days=1)).count()
    wau = db.query(User).filter(User.last_login_at >= now_utc - timedelta(days=7)).count()
    mau = db.query(User).filter(User.last_login_at >= now_utc - timedelta(days=30)).count()

    active_companies = (
        db.query(Company)
        .filter(Company.status.in_(["Active", "ACTIVE"]), Company.is_deleted == False)
        .count()
    )

    snap = telemetry.get_snapshot()
    return {
        "daily_active_users": dau,
        "weekly_active_users": wau,
        "monthly_active_users": mau,
        "active_companies": active_companies,
        "most_used_features": snap["top_features"],
        "peak_usage_periods": snap["peak_periods"],
    }


@router.get("/saas-overview", summary="Platform SaaS Business & Growth Metrics")
def get_platform_saas_overview(
    _plat_user: PlatformUser = Depends(require_any_platform_permission("companies:metadata", "health:read")),
    db: Session = Depends(get_db),
):
    """
    Platform-wide company & user growth metrics using real database records.
    Clearly distinguishes registered accounts from active (24h/7d/30d) accounts.
    """
    now_utc = datetime.utcnow()
    total_companies = db.query(Company).filter(Company.is_deleted == False).count()
    active_companies = db.query(Company).filter(Company.status.in_(["Active", "ACTIVE"]), Company.is_deleted == False).count()
    suspended_companies = db.query(Company).filter(Company.status.in_(["Suspended", "SUSPENDED"]), Company.is_deleted == False).count()

    total_registered_users = db.query(User).count()
    dau_24h = db.query(User).filter(User.last_login_at >= now_utc - timedelta(days=1)).count()
    wau_7d = db.query(User).filter(User.last_login_at >= now_utc - timedelta(days=7)).count()
    mau_30d = db.query(User).filter(User.last_login_at >= now_utc - timedelta(days=30)).count()

    cutoff_30d = now_utc - timedelta(days=30)
    recent_companies = (
        db.query(Company.created_at)
        .filter(Company.is_deleted == False, Company.created_at >= cutoff_30d)
        .all()
    )
    reg_by_day: Dict[str, int] = {}
    for (created_dt,) in recent_companies:
        if created_dt:
            d_str = created_dt.strftime("%Y-%m-%d")
            reg_by_day[d_str] = reg_by_day.get(d_str, 0) + 1

    registration_trend = [
        {"date": d, "count": reg_by_day[d]}
        for d in sorted(reg_by_day.keys())
    ]

    snap = telemetry.get_snapshot()
    return {
        "total_companies": total_companies,
        "active_companies": active_companies,
        "suspended_companies": suspended_companies,
        "total_registered_users": total_registered_users,
        "daily_active_users_24h": dau_24h,
        "weekly_active_users_7d": wau_7d,
        "monthly_active_users_30d": mau_30d,
        "new_company_registrations_30d": registration_trend,
        "platform_usage_trends": snap["top_features"],
        "subscription_metrics": None,
        "subscription_note": "Not available (subscription billing is not implemented).",
    }
