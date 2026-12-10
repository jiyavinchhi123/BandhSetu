import hashlib
import json
import logging
import os
import re
import socket
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.session import SessionLocal
from app.models.telemetry import (
    AlertRuleConfig,
    PlatformAlert,
    PlatformEvaluatorLock,
    TelemetryErrorEvent,
    TelemetryHealthCheck,
    TelemetryMetricBucket,
)
from app.services.access_control_service import AccessControlService
from app.services.notification_service import NotificationService
from app.utils.formatters import format_ist_datetime

logger = logging.getLogger("bandhsetu.telemetry")

_SENSITIVE_QUERY_KEYS = re.compile(
    r"(?i)(token|jwt|otp|password|passwd|secret|code|auth|key|session)=[^&\s]+"
)
_BEARER_PATTERN = re.compile(r"(?i)Bearer\s+[A-Za-z0-9\-_\.]+")
_JWT_PATTERN = re.compile(r"eyJ[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+")
_EMAIL_PATTERN = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_PHONE_PATTERN = re.compile(r"(?<!\d)(\+?\d[\d\-\s]{8,14}\d)(?!\d)")
_DB_URL_PATTERN = re.compile(r"(?i)(postgres(?:ql)?|mysql|sqlite|redis)://[^\s'\"`]+")
_SENSITIVE_KV_PATTERN = re.compile(
    r"(?i)\b(password|passwd|otp|secret|api_key|access_token|refresh_token|cookie|set-cookie)\s*[:=]\s*[^\s,;\"']+"
)
_NUMERIC_ID_PATTERN = re.compile(r"/\d+(?=/|$)")
_UUID_PATTERN = re.compile(
    r"/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?=/|$)"
)

MAX_PENDING_BUCKETS = 500
MAX_PENDING_ERRORS = 100
MAX_PENDING_HEALTH_CHECKS = 100
MAX_LATENCY_SAMPLES_PER_BUCKET = 50


def _sanitize_path(path: str) -> str:
    """Strip query strings and normalize numeric/UUID IDs so no PII/tokens leak."""
    clean = path.split("?")[0]
    clean = _UUID_PATTERN.sub("/{id}", clean)
    clean = _NUMERIC_ID_PATTERN.sub("/{id}", clean)
    return clean[:200]


def sanitize_error_message(raw_msg: Optional[str]) -> str:
    """Redact passwords, OTPs, JWTs, Bearer tokens, cookies, DB URLs, emails, and phones."""
    if not raw_msg:
        return "Unhandled server error"
    msg = str(raw_msg)
    msg = _DB_URL_PATTERN.sub(r"\1://[REDACTED]", msg)
    msg = _BEARER_PATTERN.sub("Bearer [REDACTED]", msg)
    msg = _JWT_PATTERN.sub("[JWT_REDACTED]", msg)
    msg = _SENSITIVE_QUERY_KEYS.sub(r"\1=[REDACTED]", msg)
    msg = _SENSITIVE_KV_PATTERN.sub(r"\1=[REDACTED]", msg)
    msg = _EMAIL_PATTERN.sub("[EMAIL_REDACTED]", msg)
    msg = _PHONE_PATTERN.sub("[PHONE_REDACTED]", msg)
    return msg[:480]


def _floor_bucket_5min(dt: datetime) -> datetime:
    """Floor a UTC naive datetime to its 5-minute bucket start."""
    minute = (dt.minute // 5) * 5
    return dt.replace(minute=minute, second=0, microsecond=0)


class PlatformTelemetryCollector:
    """
    Thread-safe telemetry collector with bounded in-memory buffers and asynchronous
    batched PostgreSQL/SQLite persistence. Never blocks or fails business requests.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self.instance_id: str = f"{socket.gethostname()[:24]}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.started_at: datetime = datetime.now(timezone.utc)
        self.last_health_check_at: Optional[datetime] = None

        # Stage 1 real-time fallback counters
        self.total_requests: int = 0
        self.total_latency_ms: float = 0.0
        self.total_4xx: int = 0
        self.total_5xx: int = 0
        self.status_counts: Dict[str, int] = {"2xx": 0, "3xx": 0, "4xx": 0, "5xx": 0}
        self.endpoint_stats: Dict[str, Dict[str, Any]] = {}
        self.recent_errors: deque = deque(maxlen=100)

        # Stage 2 bounded pending flush buffers
        # Key: (bucket_start_naive_utc, endpoint) -> dict
        self._pending_buckets: Dict[tuple, Dict[str, Any]] = {}
        # Key: fingerprint -> dict
        self._pending_errors: Dict[str, Dict[str, Any]] = {}
        # Bounded list of health check dicts
        self._pending_health_checks: deque = deque(maxlen=MAX_PENDING_HEALTH_CHECKS)

    def record_health_check(
        self,
        connected: bool = True,
        latency_ms: float = 0.0,
        status: str = "healthy",
    ) -> None:
        now_utc = datetime.now(timezone.utc)
        now_naive = now_utc.replace(tzinfo=None)
        with self._lock:
            self.last_health_check_at = now_utc
            self._pending_health_checks.append(
                {
                    "checked_at": now_naive,
                    "status": status[:30],
                    "db_connected": bool(connected),
                    "db_latency_ms": round(float(latency_ms), 2),
                }
            )

    def record_request(
        self,
        method: str,
        path: str,
        status_code: int,
        latency_ms: Optional[float] = None,
        duration_ms: Optional[float] = None,
        trace_id: Optional[str] = None,
        request_id: Optional[str] = None,
        error_type: Optional[str] = None,
        error_detail: Optional[str] = None,
        error_summary: Optional[str] = None,
    ) -> None:
        effective_latency = float(latency_ms if latency_ms is not None else (duration_ms or 0.0))
        effective_trace = trace_id or request_id
        effective_detail = error_detail or error_summary
        clean_path = _sanitize_path(path)
        endpoint_key = f"{method.upper()} {clean_path}"
        now_utc = datetime.now(timezone.utc)
        now_naive = now_utc.replace(tzinfo=None)
        bucket_start = _floor_bucket_5min(now_naive)

        if 200 <= status_code < 300:
            bucket_col = "2xx"
        elif 300 <= status_code < 400:
            bucket_col = "3xx"
        elif 400 <= status_code < 500:
            bucket_col = "4xx"
        else:
            bucket_col = "5xx"

        with self._lock:
            # 1. Stage 1 in-memory counters
            self.total_requests += 1
            self.total_latency_ms += effective_latency
            self.status_counts[bucket_col] = self.status_counts.get(bucket_col, 0) + 1
            if status_code >= 500:
                self.total_5xx += 1
            elif status_code >= 400:
                self.total_4xx += 1

            ep = self.endpoint_stats.setdefault(
                endpoint_key,
                {"count": 0, "total_ms": 0.0, "max_ms": 0.0, "errors_5xx": 0},
            )
            ep["count"] += 1
            ep["total_ms"] += effective_latency
            if effective_latency > ep["max_ms"]:
                ep["max_ms"] = effective_latency
            if status_code >= 500:
                ep["errors_5xx"] += 1

            # 2. Stage 2 bounded pending bucket accumulation
            b_key = (bucket_start, endpoint_key)
            if b_key not in self._pending_buckets and len(self._pending_buckets) >= MAX_PENDING_BUCKETS:
                # Evict oldest bucket key to keep memory strictly bounded
                oldest_key = min(self._pending_buckets.keys(), key=lambda k: k[0])
                self._pending_buckets.pop(oldest_key, None)

            pb = self._pending_buckets.setdefault(
                b_key,
                {
                    "bucket_start": bucket_start,
                    "endpoint": endpoint_key[:255],
                    "request_count": 0,
                    "total_latency_ms": 0.0,
                    "max_latency_ms": 0.0,
                    "latency_samples": [],
                    "status_2xx": 0,
                    "status_3xx": 0,
                    "status_4xx": 0,
                    "status_5xx": 0,
                },
            )
            pb["request_count"] += 1
            pb["total_latency_ms"] += effective_latency
            if effective_latency > pb["max_latency_ms"]:
                pb["max_latency_ms"] = effective_latency
            if len(pb["latency_samples"]) < MAX_LATENCY_SAMPLES_PER_BUCKET:
                pb["latency_samples"].append(round(effective_latency, 2))
            pb[f"status_{bucket_col}"] += 1

            # 3. Error tracking (5xx or explicit error)
            if status_code >= 500 or error_type:
                safe_msg = sanitize_error_message(effective_detail or f"HTTP {status_code} on {endpoint_key}")
                err_type_clean = (error_type or f"HTTP_{status_code}")[:120]
                self.recent_errors.appendleft(
                    {
                        "timestamp": now_utc.isoformat(),
                        "timestamp_ist": format_ist_datetime(now_utc),
                        "endpoint": endpoint_key,
                        "status_code": status_code,
                        "severity": "CRITICAL" if status_code >= 500 else "WARNING",
                        "error_type": err_type_clean,
                        "request_id": effective_trace or "n/a",
                        "trace_id": effective_trace or "n/a",
                        "summary": safe_msg[:200],
                        "message": safe_msg[:200],
                    }
                )

                fp = hashlib.sha256(
                    f"{err_type_clean}:{endpoint_key}:{status_code}".encode("utf-8")
                ).hexdigest()[:32]
                if fp not in self._pending_errors and len(self._pending_errors) >= MAX_PENDING_ERRORS:
                    oldest_fp = min(
                        self._pending_errors.keys(),
                        key=lambda k: self._pending_errors[k]["last_seen_at"],
                    )
                    self._pending_errors.pop(oldest_fp, None)

                pe = self._pending_errors.get(fp)
                if pe is None:
                    self._pending_errors[fp] = {
                        "fingerprint": fp,
                        "error_type": err_type_clean,
                        "sanitized_message": safe_msg,
                        "endpoint": endpoint_key[:255],
                        "http_status": int(status_code),
                        "last_trace_id": (effective_trace or "n/a")[:64],
                        "occurrence_count": 1,
                        "first_seen_at": now_naive,
                        "last_seen_at": now_naive,
                    }
                else:
                    pe["occurrence_count"] += 1
                    pe["last_seen_at"] = now_naive
                    pe["sanitized_message"] = safe_msg
                    if effective_trace:
                        pe["last_trace_id"] = effective_trace[:64]

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            uptime_seconds = int((datetime.now(timezone.utc) - self.started_at).total_seconds())
            avg_latency = (
                round(self.total_latency_ms / self.total_requests, 2)
                if self.total_requests > 0
                else 0.0
            )
            error_rate = (
                round((self.total_5xx / self.total_requests) * 100, 2)
                if self.total_requests > 0
                else 0.0
            )
            availability = (
                round(((self.total_requests - self.total_5xx) / self.total_requests) * 100, 2)
                if self.total_requests > 0
                else None
            )

            slow_endpoints = []
            for ep_name, stats in self.endpoint_stats.items():
                count = stats["count"]
                if count > 0:
                    slow_endpoints.append(
                        {
                            "endpoint": ep_name,
                            "request_count": count,
                            "avg_latency_ms": round(stats["total_ms"] / count, 2),
                            "max_latency_ms": round(stats["max_ms"], 2),
                            "errors_5xx": stats["errors_5xx"],
                        }
                    )
            slow_endpoints.sort(key=lambda x: x["avg_latency_ms"], reverse=True)

            return {
                "uptime_seconds": uptime_seconds,
                "last_health_check_at": (
                    self.last_health_check_at.isoformat() if self.last_health_check_at else None
                ),
                "last_health_check_ist": (
                    format_ist_datetime(self.last_health_check_at) if self.last_health_check_at else None
                ),
                "total_requests": self.total_requests,
                "avg_response_time_ms": avg_latency,
                "error_rate_pct": error_rate,
                "availability_pct": availability,
                "api_availability_pct": availability,
                "error_count": self.total_5xx,
                "warning_count": self.total_4xx,
                "total_4xx": self.total_4xx,
                "total_5xx": self.total_5xx,
                "status_distribution": dict(self.status_counts),
                "slow_endpoints": slow_endpoints[:10],
                "top_features": [
                    {"feature": s["endpoint"], "hits": s["request_count"]}
                    for s in sorted(slow_endpoints, key=lambda x: x["request_count"], reverse=True)[:8]
                ],
                "peak_periods": [],
                "recent_errors": list(self.recent_errors),
            }

    def get_pending_buffers_copy(self) -> Dict[str, Any]:
        """Non-destructive snapshot of unflushed pending items for live-accurate queries."""
        with self._lock:
            return {
                "buckets": [dict(v, latency_samples=list(v["latency_samples"])) for v in self._pending_buckets.values()],
                "errors": [dict(v) for v in self._pending_errors.values()],
            }

    def flush_to_db(self, db: Optional[Session] = None) -> bool:
        """
        Flush pending in-memory telemetry buckets, errors, and health checks into DB.
        Never raises exceptions so business operations and schedulers stay resilient.
        """
        with self._lock:
            buckets_to_flush = self._pending_buckets
            errors_to_flush = self._pending_errors
            health_to_flush = list(self._pending_health_checks)
            if not buckets_to_flush and not errors_to_flush and not health_to_flush:
                return True
            self._pending_buckets = {}
            self._pending_errors = {}
            self._pending_health_checks.clear()

        owns_session = db is None
        session = db or SessionLocal()
        try:
            # 1. Upsert time-bucketed metrics keyed by (bucket_start, instance_id, endpoint)
            for b in buckets_to_flush.values():
                existing = (
                    session.query(TelemetryMetricBucket)
                    .filter(
                        TelemetryMetricBucket.bucket_start == b["bucket_start"],
                        TelemetryMetricBucket.instance_id == self.instance_id,
                        TelemetryMetricBucket.endpoint == b["endpoint"],
                    )
                    .first()
                )
                if existing:
                    existing.request_count += b["request_count"]
                    existing.total_latency_ms += b["total_latency_ms"]
                    if b["max_latency_ms"] > existing.max_latency_ms:
                        existing.max_latency_ms = b["max_latency_ms"]
                    existing.status_2xx += b["status_2xx"]
                    existing.status_3xx += b["status_3xx"]
                    existing.status_4xx += b["status_4xx"]
                    existing.status_5xx += b["status_5xx"]
                    try:
                        prev_samples = json.loads(existing.latency_samples_json or "[]")
                    except Exception:
                        prev_samples = []
                    merged_samples = (prev_samples + b["latency_samples"])[-MAX_LATENCY_SAMPLES_PER_BUCKET:]
                    existing.latency_samples_json = json.dumps(merged_samples)
                else:
                    session.add(
                        TelemetryMetricBucket(
                            bucket_start=b["bucket_start"],
                            instance_id=self.instance_id,
                            endpoint=b["endpoint"],
                            request_count=b["request_count"],
                            total_latency_ms=b["total_latency_ms"],
                            max_latency_ms=b["max_latency_ms"],
                            latency_samples_json=json.dumps(
                                b["latency_samples"][:MAX_LATENCY_SAMPLES_PER_BUCKET]
                            ),
                            status_2xx=b["status_2xx"],
                            status_3xx=b["status_3xx"],
                            status_4xx=b["status_4xx"],
                            status_5xx=b["status_5xx"],
                        )
                    )

            # 2. Upsert grouped errors by fingerprint
            for err in errors_to_flush.values():
                existing_err = (
                    session.query(TelemetryErrorEvent)
                    .filter(TelemetryErrorEvent.fingerprint == err["fingerprint"])
                    .first()
                )
                if existing_err:
                    existing_err.occurrence_count += err["occurrence_count"]
                    existing_err.last_seen_at = err["last_seen_at"]
                    existing_err.sanitized_message = err["sanitized_message"]
                    existing_err.last_trace_id = err["last_trace_id"]
                else:
                    session.add(
                        TelemetryErrorEvent(
                            fingerprint=err["fingerprint"],
                            error_type=err["error_type"],
                            sanitized_message=err["sanitized_message"],
                            endpoint=err["endpoint"],
                            http_status=err["http_status"],
                            last_trace_id=err["last_trace_id"],
                            occurrence_count=err["occurrence_count"],
                            first_seen_at=err["first_seen_at"],
                            last_seen_at=err["last_seen_at"],
                        )
                    )

            # 3. Insert health check logs
            for hc in health_to_flush:
                session.add(
                    TelemetryHealthCheck(
                        checked_at=hc["checked_at"],
                        status=hc["status"],
                        db_connected=hc["db_connected"],
                        db_latency_ms=hc["db_latency_ms"],
                    )
                )

            session.commit()
            return True
        except Exception as exc:
            logger.warning(f"Telemetry DB flush failed safely (ignored): {exc}")
            try:
                session.rollback()
            except Exception:
                pass
            return False
        finally:
            if owns_session:
                session.close()

    def ensure_default_alert_rules(self, db: Session) -> None:
        """Idempotently seed configurable Stage 3 alert rules."""
        defaults = [
            {
                "rule_key": "HIGH_5XX_RATE",
                "display_name": "High 5xx Error Rate",
                "description": "Triggers when 5xx percentage exceeds threshold within the evaluation window.",
                "severity": "CRITICAL",
                "enabled": True,
                "threshold_value": float(settings.ALERT_ERROR_RATE_THRESHOLD_PCT),
                "evaluation_window_minutes": 15,
                "min_sample_count": 10,
                "consecutive_failures_required": 1,
                "cooldown_minutes": int(settings.ALERT_COOLDOWN_MINUTES),
            },
            {
                "rule_key": "HIGH_P95_LATENCY",
                "display_name": "Elevated API p95 Latency",
                "description": "Triggers when API p95 latency (ms) exceeds threshold with at least 20 samples.",
                "severity": "WARNING",
                "enabled": True,
                "threshold_value": float(settings.ALERT_LATENCY_THRESHOLD_MS),
                "evaluation_window_minutes": 15,
                "min_sample_count": 20,
                "consecutive_failures_required": 1,
                "cooldown_minutes": int(settings.ALERT_COOLDOWN_MINUTES),
            },
            {
                "rule_key": "DB_UNAVAILABLE",
                "display_name": "Database Connectivity Lost",
                "description": "Triggers immediately when internal health checks fail to reach the database.",
                "severity": "CRITICAL",
                "enabled": True,
                "threshold_value": 1.0,
                "evaluation_window_minutes": 5,
                "min_sample_count": 1,
                "consecutive_failures_required": 1,
                "cooldown_minutes": 5,
            },
            {
                "rule_key": "HEALTH_CHECK_FAILED",
                "display_name": "Repeated Health Check Failures",
                "description": "Triggers after consecutive failed /health checks to filter transient blips.",
                "severity": "CRITICAL",
                "enabled": True,
                "threshold_value": 2.0,
                "evaluation_window_minutes": 10,
                "min_sample_count": 1,
                "consecutive_failures_required": 2,
                "cooldown_minutes": 10,
            },
            {
                "rule_key": "REPEATED_ERRORS",
                "display_name": "Repeated Application Errors",
                "description": "Triggers when a grouped error fingerprint exceeds the occurrence threshold.",
                "severity": "WARNING",
                "enabled": True,
                "threshold_value": float(settings.ALERT_REPEATED_ERROR_THRESHOLD),
                "evaluation_window_minutes": 15,
                "min_sample_count": 1,
                "consecutive_failures_required": 1,
                "cooldown_minutes": int(settings.ALERT_COOLDOWN_MINUTES),
            },
            {
                "rule_key": "TELEMETRY_LAG",
                "display_name": "Telemetry Processing Lag",
                "description": "Triggers when pending telemetry buckets queue exceeds safe threshold.",
                "severity": "WARNING",
                "enabled": True,
                "threshold_value": 400.0,
                "evaluation_window_minutes": 15,
                "min_sample_count": 1,
                "consecutive_failures_required": 1,
                "cooldown_minutes": 15,
            },
            {
                "rule_key": "BACKUP_FAILED",
                "display_name": "Encrypted Backup Failure",
                "description": "Triggers when automated backup health reports an SLA or verification failure.",
                "severity": "CRITICAL",
                "enabled": True,
                "threshold_value": 1.0,
                "evaluation_window_minutes": 60,
                "min_sample_count": 1,
                "consecutive_failures_required": 1,
                "cooldown_minutes": 30,
            },
        ]
        existing_keys = {r.rule_key for r in db.query(AlertRuleConfig.rule_key).all()}
        added = False
        for d in defaults:
            if d["rule_key"] not in existing_keys:
                db.add(AlertRuleConfig(**d))
                added = True
        if added:
            db.commit()

    def acquire_evaluator_lease(self, db: Session, holder_id: Optional[str] = None, lease_seconds: int = 50) -> bool:
        """
        Coordinate alert evaluation across multiple workers (--workers 2) using a DB lease.
        Returns True only for the worker holding the active lease.
        """
        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        actor = holder_id or self.instance_id
        try:
            lock = (
                db.query(PlatformEvaluatorLock)
                .filter(PlatformEvaluatorLock.lock_key == "alert_evaluator")
                .first()
            )
            if lock is None:
                db.add(
                    PlatformEvaluatorLock(
                        lock_key="alert_evaluator",
                        holder_instance_id=actor,
                        lease_until=now_naive + timedelta(seconds=lease_seconds),
                        updated_at=now_naive,
                    )
                )
                db.commit()
                return True
            if lock.lease_until <= now_naive or lock.holder_instance_id == actor:
                lock.holder_instance_id = actor
                lock.lease_until = now_naive + timedelta(seconds=lease_seconds)
                lock.updated_at = now_naive
                db.commit()
                return True
            return False
        except Exception:
            try:
                db.rollback()
            except Exception:
                pass
            return False

    def evaluate_alerts(self, db: Session) -> int:
        """
        Evaluate configurable operational alert rules with multi-instance safety,
        lifecycle tracking (Triggered -> Acknowledged -> Resolved -> Reopened),
        cooldown deduplication, notifications, and audit logging (business_id=0).
        """
        self.ensure_default_alert_rules(db)
        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        rules_map = {
            r.rule_key: r
            for r in db.query(AlertRuleConfig).all()
        }

        def _compute_p95(samples: List[float]) -> Optional[float]:
            if len(samples) < 20:
                return None
            s = sorted(samples)
            import math
            idx = max(0, min(len(s) - 1, math.ceil(0.95 * len(s)) - 1))
            return round(float(s[idx]), 2)

        def _eval_window(rule_key: str, default_mins: int = 15) -> datetime:
            rc = rules_map.get(rule_key)
            mins = rc.evaluation_window_minutes if rc else default_mins
            return now_naive - timedelta(minutes=max(1, mins))

        # Gather metrics for largest needed window (up to 60m)
        max_win = max((r.evaluation_window_minutes for r in rules_map.values()), default=15)
        all_recent_buckets = (
            db.query(TelemetryMetricBucket)
            .filter(TelemetryMetricBucket.bucket_start >= now_naive - timedelta(minutes=max_win))
            .all()
        )

        # 1. HIGH_5XX_RATE
        r_5xx = rules_map.get("HIGH_5XX_RATE")
        w_5xx = _eval_window("HIGH_5XX_RATE", 15)
        b_5xx = [b for b in all_recent_buckets if b.bucket_start >= w_5xx]
        req_5xx = sum(b.request_count for b in b_5xx)
        cnt_5xx = sum(b.status_5xx for b in b_5xx)
        err_rate_pct = (cnt_5xx / req_5xx) * 100.0 if req_5xx > 0 else 0.0

        # 2. HIGH_P95_LATENCY
        r_lat = rules_map.get("HIGH_P95_LATENCY")
        w_lat = _eval_window("HIGH_P95_LATENCY", 15)
        b_lat = [b for b in all_recent_buckets if b.bucket_start >= w_lat]
        req_lat = sum(b.request_count for b in b_lat)
        lat_samples: List[float] = []
        for b in b_lat:
            try:
                lat_samples.extend(json.loads(b.latency_samples_json or "[]"))
            except Exception:
                pass
        p95_ms = _compute_p95(lat_samples)

        # 3 & 4. Health checks
        r_db = rules_map.get("DB_UNAVAILABLE")
        r_hc = rules_map.get("HEALTH_CHECK_FAILED")
        hc_req_count = max(1, r_hc.consecutive_failures_required if r_hc else 2)
        recent_hcs = (
            db.query(TelemetryHealthCheck)
            .order_by(TelemetryHealthCheck.checked_at.desc())
            .limit(max(5, hc_req_count))
            .all()
        )
        latest_hc = recent_hcs[0] if recent_hcs else None
        consecutive_hc_failures = 0
        for hc in recent_hcs:
            if hc.status != "healthy" or not hc.db_connected:
                consecutive_hc_failures += 1
            else:
                break

        # 5. REPEATED_ERRORS
        r_rep = rules_map.get("REPEATED_ERRORS")
        w_rep = _eval_window("REPEATED_ERRORS", 15)
        rep_thresh = int(r_rep.threshold_value) if r_rep else settings.ALERT_REPEATED_ERROR_THRESHOLD
        repeated_err = (
            db.query(TelemetryErrorEvent)
            .filter(
                TelemetryErrorEvent.last_seen_at >= w_rep,
                TelemetryErrorEvent.occurrence_count >= rep_thresh,
            )
            .order_by(TelemetryErrorEvent.occurrence_count.desc())
            .first()
        )

        # 6. TELEMETRY_LAG
        r_lag = rules_map.get("TELEMETRY_LAG")
        with self._lock:
            pending_bucket_count = len(self._pending_buckets)

        evaluations = [
            {
                "alert_key": "HIGH_5XX_RATE",
                "rule": r_5xx,
                "triggered": bool(
                    r_5xx and r_5xx.enabled and req_5xx >= r_5xx.min_sample_count and err_rate_pct > r_5xx.threshold_value
                ),
                "title": "High 5xx Error Rate",
                "message": sanitize_error_message(
                    f"5xx error rate is {err_rate_pct:.2f}% over the last {r_5xx.evaluation_window_minutes if r_5xx else 15}m "
                    f"(threshold {r_5xx.threshold_value if r_5xx else settings.ALERT_ERROR_RATE_THRESHOLD_PCT}%)."
                ),
                "metric_value": round(err_rate_pct, 2),
                "trace_id": None,
                "fingerprint": None,
            },
            {
                "alert_key": "HIGH_P95_LATENCY",
                "rule": r_lat,
                "triggered": bool(
                    r_lat and r_lat.enabled and p95_ms is not None and req_lat >= r_lat.min_sample_count and p95_ms > r_lat.threshold_value
                ),
                "title": "Elevated API p95 Latency",
                "message": sanitize_error_message(
                    f"API p95 latency is {p95_ms:.1f}ms (threshold {r_lat.threshold_value if r_lat else settings.ALERT_LATENCY_THRESHOLD_MS}ms)."
                    if p95_ms is not None
                    else "API p95 latency within threshold."
                ),
                "metric_value": p95_ms if p95_ms is not None else 0.0,
                "trace_id": None,
                "fingerprint": None,
            },
            {
                "alert_key": "DB_UNAVAILABLE",
                "rule": r_db,
                "triggered": bool(r_db and r_db.enabled and latest_hc is not None and not latest_hc.db_connected),
                "title": "Database Connectivity Lost",
                "message": "Latest internal health check reported database disconnected.",
                "metric_value": 0.0,
                "trace_id": None,
                "fingerprint": None,
            },
            {
                "alert_key": "HEALTH_CHECK_FAILED",
                "rule": r_hc,
                "triggered": bool(
                    r_hc and r_hc.enabled and consecutive_hc_failures >= max(1, r_hc.consecutive_failures_required)
                ),
                "title": "Repeated Health Check Failures",
                "message": f"{consecutive_hc_failures} consecutive internal health checks reported degraded status.",
                "metric_value": float(consecutive_hc_failures),
                "trace_id": None,
                "fingerprint": None,
            },
            {
                "alert_key": "REPEATED_ERRORS",
                "rule": r_rep,
                "triggered": bool(r_rep and r_rep.enabled and repeated_err is not None),
                "title": "Repeated Application Error Detected",
                "message": sanitize_error_message(
                    f"{repeated_err.error_type} on {repeated_err.endpoint} occurred {repeated_err.occurrence_count} times."
                    if repeated_err
                    else "Repeated error threshold exceeded."
                ),
                "metric_value": float(repeated_err.occurrence_count) if repeated_err else 0.0,
                "trace_id": repeated_err.last_trace_id if repeated_err else None,
                "fingerprint": repeated_err.fingerprint if repeated_err else None,
            },
            {
                "alert_key": "TELEMETRY_LAG",
                "rule": r_lag,
                "triggered": bool(r_lag and r_lag.enabled and pending_bucket_count >= r_lag.threshold_value),
                "title": "Telemetry Processing Lag",
                "message": f"Pending telemetry bucket buffer reached {pending_bucket_count} items (threshold {int(r_lag.threshold_value) if r_lag else 400}).",
                "metric_value": float(pending_bucket_count),
                "trace_id": None,
                "fingerprint": None,
            },
        ]

        # 7. BACKUP_FAILED (only evaluated for local SQLite backup engine)
        r_bkp = rules_map.get("BACKUP_FAILED")
        bkp_alert_active = False
        bkp_msg = "Backup service healthy."
        if settings.normalized_database_url.startswith("sqlite"):
            try:
                from app.services.backup_service import BackupService
                bh = BackupService.get_backup_health_status()
                if bh.get("alert"):
                    bkp_alert_active = True
                    bkp_msg = bh.get("alert_message") or "Encrypted backup SLA alert."
            except Exception:
                pass
        evaluations.append(
            {
                "alert_key": "BACKUP_FAILED",
                "rule": r_bkp,
                "triggered": bool(r_bkp and r_bkp.enabled and bkp_alert_active),
                "title": "Encrypted Backup Failure",
                "message": sanitize_error_message(bkp_msg),
                "metric_value": 1.0 if bkp_alert_active else 0.0,
                "trace_id": None,
                "fingerprint": None,
            }
        )

        active_statuses = ("Active", "Triggered", "Acknowledged", "Reopened")
        changes = 0

        for ev in evaluations:
            rc = ev["rule"]
            severity = rc.severity if rc else "WARNING"
            thresh = rc.threshold_value if rc else 0.0
            cooldown_mins = rc.cooldown_minutes if rc else settings.ALERT_COOLDOWN_MINUTES
            cooldown_cutoff = now_naive - timedelta(minutes=max(1, cooldown_mins))

            existing_active = (
                db.query(PlatformAlert)
                .filter(
                    PlatformAlert.alert_key == ev["alert_key"],
                    PlatformAlert.status.in_(active_statuses),
                )
                .order_by(PlatformAlert.triggered_at.desc())
                .first()
            )

            if ev["triggered"]:
                if existing_active:
                    existing_active.occurrence_count = (existing_active.occurrence_count or 1) + 1
                    existing_active.last_seen_at = now_naive
                    existing_active.metric_value = ev["metric_value"]
                    existing_active.message = ev["message"]
                    if ev["trace_id"]:
                        existing_active.related_trace_id = ev["trace_id"]
                    if ev["fingerprint"]:
                        existing_active.related_error_fingerprint = ev["fingerprint"]
                else:
                    latest_resolved = (
                        db.query(PlatformAlert)
                        .filter(
                            PlatformAlert.alert_key == ev["alert_key"],
                            PlatformAlert.status == "Resolved",
                        )
                        .order_by(PlatformAlert.resolved_at.desc())
                        .first()
                    )
                    if latest_resolved and latest_resolved.resolved_at and latest_resolved.resolved_at >= cooldown_cutoff:
                        continue  # Cooldown active: prevent alert storm

                    if latest_resolved:
                        # Reopen previously resolved alert when condition recurs after cooldown
                        latest_resolved.status = "Reopened"
                        latest_resolved.reopened_count = (latest_resolved.reopened_count or 0) + 1
                        latest_resolved.occurrence_count = (latest_resolved.occurrence_count or 1) + 1
                        latest_resolved.reopened_at = now_naive
                        latest_resolved.last_seen_at = now_naive
                        latest_resolved.resolved_at = None
                        latest_resolved.resolved_by_id = None
                        latest_resolved.metric_value = ev["metric_value"]
                        latest_resolved.message = ev["message"]
                        if ev["trace_id"]:
                            latest_resolved.related_trace_id = ev["trace_id"]
                        if ev["fingerprint"]:
                            latest_resolved.related_error_fingerprint = ev["fingerprint"]
                        db.flush()
                        AccessControlService.log_audit(
                            db,
                            action=f"ALERT_REOPENED:{ev['alert_key']}",
                            user_id=None,
                            user_email="system@telemetry",
                            user_role="SYSTEM",
                            details=ev["message"],
                            business_id=0,
                        )
                        NotificationService.notify_alert(
                            db,
                            alert_id=latest_resolved.id,
                            alert_key=ev["alert_key"],
                            severity=severity,
                            title=ev["title"],
                            sanitized_message=ev["message"],
                            cooldown_minutes=cooldown_mins,
                            alert_context={
                                "alert_key": ev["alert_key"],
                                "incident_status": "REOPENED",
                            },
                        )
                        changes += 1
                    else:
                        new_alert = PlatformAlert(
                            alert_key=ev["alert_key"],
                            severity=severity,
                            status="Triggered",
                            title=ev["title"],
                            message=ev["message"],
                            metric_value=ev["metric_value"],
                            threshold_value=thresh,
                            occurrence_count=1,
                            triggered_at=now_naive,
                            last_seen_at=now_naive,
                            related_trace_id=ev["trace_id"],
                            related_error_fingerprint=ev["fingerprint"],
                        )
                        db.add(new_alert)
                        db.flush()
                        AccessControlService.log_audit(
                            db,
                            action=f"ALERT_TRIGGERED:{ev['alert_key']}",
                            user_id=None,
                            user_email="system@telemetry",
                            user_role="SYSTEM",
                            details=ev["message"],
                            business_id=0,
                        )
                        NotificationService.notify_alert(
                            db,
                            alert_id=new_alert.id,
                            alert_key=ev["alert_key"],
                            severity=severity,
                            title=ev["title"],
                            sanitized_message=ev["message"],
                            cooldown_minutes=cooldown_mins,
                            alert_context={
                                "alert_key": ev["alert_key"],
                                "incident_status": "NEW",
                            },
                        )
                        changes += 1
            elif existing_active:
                existing_active.status = "Resolved"
                existing_active.resolved_at = now_naive
                existing_active.last_seen_at = now_naive
                AccessControlService.log_audit(
                    db,
                    action=f"ALERT_RESOLVED:{ev['alert_key']}",
                    user_id=None,
                    user_email="system@telemetry",
                    user_role="SYSTEM",
                    details=f"Alert {ev['alert_key']} condition cleared.",
                    business_id=0,
                )
                NotificationService.notify_recovery(
                    db,
                    alert_id=existing_active.id,
                    alert_key=ev["alert_key"],
                    severity=severity,
                    title=existing_active.title,
                    sanitized_message=f"Alert {ev['alert_key']} condition cleared and recovered.",
                    alert_context={
                        "alert_key": ev["alert_key"],
                        "incident_status": "RESOLVED",
                    },
                )
                changes += 1

        db.commit()
        return changes

    def prune_old_telemetry(self, db: Session) -> Dict[str, int]:
        """Delete expired telemetry rows according to configured retention days."""
        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        bucket_cutoff = now_naive - timedelta(days=settings.TELEMETRY_RETENTION_DAYS)
        hc_cutoff = now_naive - timedelta(days=settings.HEALTH_CHECK_RETENTION_DAYS)

        b_del = (
            db.query(TelemetryMetricBucket)
            .filter(TelemetryMetricBucket.bucket_start < bucket_cutoff)
            .delete(synchronize_session=False)
        )
        e_del = (
            db.query(TelemetryErrorEvent)
            .filter(TelemetryErrorEvent.last_seen_at < bucket_cutoff)
            .delete(synchronize_session=False)
        )
        h_del = (
            db.query(TelemetryHealthCheck)
            .filter(TelemetryHealthCheck.checked_at < hc_cutoff)
            .delete(synchronize_session=False)
        )
        a_del = (
            db.query(PlatformAlert)
            .filter(
                PlatformAlert.status == "Resolved",
                PlatformAlert.resolved_at < bucket_cutoff,
            )
            .delete(synchronize_session=False)
        )
        db.commit()
        return {
            "buckets_deleted": int(b_del or 0),
            "errors_deleted": int(e_del or 0),
            "health_checks_deleted": int(h_del or 0),
            "alerts_deleted": int(a_del or 0),
        }


telemetry = PlatformTelemetryCollector()
