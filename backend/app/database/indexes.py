import logging
from typing import Dict, Any, List
from sqlalchemy import text, Engine
from sqlalchemy.orm import Query

logger = logging.getLogger("bandhsetu.database.indexes")

INDEX_DEFINITIONS = [
    # Workers: Composite filtering by status, name, and town
    "CREATE INDEX IF NOT EXISTS idx_workers_status_name ON workers(status, full_name);",
    "CREATE INDEX IF NOT EXISTS idx_workers_town_status ON workers(town, status);",
    "CREATE INDEX IF NOT EXISTS idx_workers_joining_date ON workers(joining_date);",

    # Work Distributions: Consignment tracking, custody checks, reports
    "CREATE INDEX IF NOT EXISTS idx_work_dist_worker_status ON work_distributions(worker_id, status);",
    "CREATE INDEX IF NOT EXISTS idx_work_dist_worker_date ON work_distributions(worker_id, issue_date);",
    "CREATE INDEX IF NOT EXISTS idx_work_dist_status_date ON work_distributions(status, issue_date);",
    "CREATE INDEX IF NOT EXISTS idx_work_dist_item_date ON work_distributions(item_id, issue_date);",
    "CREATE INDEX IF NOT EXISTS idx_work_dist_batch_code ON work_distributions(batch_code);",

    # Work Returns: Return and quality inspection lookups
    "CREATE INDEX IF NOT EXISTS idx_work_returns_worker_date ON work_returns(worker_id, return_date);",
    "CREATE INDEX IF NOT EXISTS idx_work_returns_dist_date ON work_returns(distribution_id, return_date);",

    # Material Transactions: Dual debit-credit khata ledger queries
    "CREATE INDEX IF NOT EXISTS idx_mat_txns_worker_date ON material_transactions(worker_id, transaction_date);",
    "CREATE INDEX IF NOT EXISTS idx_mat_txns_type_date ON material_transactions(transaction_type, transaction_date);",

    # Money Transactions: Financial debit-credit khata ledger queries
    "CREATE INDEX IF NOT EXISTS idx_money_txns_worker_date ON money_transactions(worker_id, transaction_date);",
    "CREATE INDEX IF NOT EXISTS idx_money_txns_type_date ON money_transactions(transaction_type, transaction_date);",

    # Payment Records: Wage payouts & advance auditing
    "CREATE INDEX IF NOT EXISTS idx_payments_worker_date ON payment_records(worker_id, payment_date);",

    # Audit Logs: Administrative tracking & security audit
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_user_date ON audit_logs(user_id, created_at);",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_action_date ON audit_logs(action, created_at);",

    # Users & Auth: Phone / Email login lookups
    "CREATE INDEX IF NOT EXISTS idx_users_email_phone ON users(email, phone);",

    # Password Reset OTP: Expiration & Verification lookup
    "CREATE INDEX IF NOT EXISTS idx_otp_email_created ON password_reset_otps(email, created_at);",
    "CREATE INDEX IF NOT EXISTS idx_otp_expires_used ON password_reset_otps(expires_at, is_used);",

    # Multi-Tenant Business Isolation Indexes
    "CREATE INDEX IF NOT EXISTS idx_workers_business_status ON workers(business_id, status);",
    "CREATE INDEX IF NOT EXISTS idx_items_business_active ON items(business_id, is_active);",
    "CREATE INDEX IF NOT EXISTS idx_dist_business_status ON work_distributions(business_id, status);",
    "CREATE INDEX IF NOT EXISTS idx_users_business_role ON users(business_id, role);",
    "CREATE INDEX IF NOT EXISTS idx_money_business_worker ON money_transactions(business_id, worker_id);",
    "CREATE INDEX IF NOT EXISTS idx_returns_business_worker ON work_returns(business_id, worker_id);",
    "CREATE INDEX IF NOT EXISTS idx_payments_business_worker ON payment_records(business_id, worker_id);",
    "CREATE INDEX IF NOT EXISTS idx_audit_business_user ON audit_logs(business_id, user_id);",

    # User Sessions & Invitations Indexes
    "CREATE INDEX IF NOT EXISTS idx_user_sessions_user_active ON user_sessions(user_id, is_active);",
    "CREATE INDEX IF NOT EXISTS idx_user_invitations_biz_status ON user_invitations(business_id, status);",
    "CREATE INDEX IF NOT EXISTS idx_mfa_challenges_user_used ON mfa_challenges(user_id, is_used);",

    # Platform Identity, Sessions, MFA & Invitations Indexes
    "CREATE INDEX IF NOT EXISTS idx_platform_users_role_active ON platform_users(role, is_active);",
    "CREATE INDEX IF NOT EXISTS idx_platform_sessions_user_active ON platform_sessions(platform_user_id, is_active);",
    "CREATE INDEX IF NOT EXISTS idx_platform_mfa_user_used ON platform_mfa_challenges(platform_user_id, is_used);",
    "CREATE INDEX IF NOT EXISTS idx_platform_invitations_status ON platform_invitations(status, expires_at);",

    # Persistent Telemetry & Alerts Indexes (Stage 2)
    "CREATE INDEX IF NOT EXISTS idx_telemetry_bucket_start_ep ON telemetry_metric_buckets(bucket_start, endpoint);",
    "CREATE INDEX IF NOT EXISTS idx_telemetry_errors_last_seen ON telemetry_error_events(last_seen_at);",
    "CREATE INDEX IF NOT EXISTS idx_telemetry_health_checked_at ON telemetry_health_checks(checked_at);",
    "CREATE INDEX IF NOT EXISTS idx_platform_alerts_key_status ON platform_alerts(alert_key, status);",

    # Stage 4 SaaS Operations & Audit Indexes
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_biz_id_desc ON audit_logs(business_id, id DESC);",
    "CREATE INDEX IF NOT EXISTS idx_companies_status_created ON companies(status, is_deleted, created_at);",
    "CREATE INDEX IF NOT EXISTS idx_users_biz_last_login ON users(business_id, last_login_at);",
]


def ensure_version_columns(engine: Engine) -> int:
    """
    Idempotently ensures the 'version' column exists on core entities
    for optimistic locking and concurrent conflict detection without data loss.
    """
    applied = 0
    with engine.connect() as conn:
        for tbl in ["workers", "work_distributions", "items"]:
            try:
                conn.execute(text(f"ALTER TABLE {tbl} ADD COLUMN version INTEGER NOT NULL DEFAULT 1;"))
                conn.commit()
                applied += 1
            except Exception:
                pass  # Column already exists or already migrated
    return applied


def ensure_multi_tenant_schema(engine: Engine) -> int:
    """
    Idempotently ensures the 'companies' table exists and migrates all existing tables
    to include 'business_id', 'is_primary_admin', and 'authorized_by_id'.
    Seeds Default Company 1 ('Vinchhi Bandhej') and links all existing records
    to Company 1 so that ZERO existing data is lost or reset.
    """
    from app.database.session import Base
    from app.models.company import Company
    from app.models.user_session import UserSession
    from app.models.user_invitation import UserInvitation
    from app.models.mfa_challenge import MfaChallenge
    from app.models.platform_user import PlatformUser
    from app.models.platform_session import PlatformSession
    from app.models.platform_mfa_challenge import PlatformMfaChallenge
    from app.models.platform_invitation import PlatformInvitation
    from app.models.email_verification import EmailVerificationToken
    from app.models.telemetry import (
        TelemetryMetricBucket,
        TelemetryErrorEvent,
        TelemetryHealthCheck,
        PlatformAlert,
        AlertRuleConfig,
        PlatformIncident,
        PlatformIncidentNote,
        PlatformNotification,
        PlatformNotificationSettings,
        PlatformNotificationRecipient,
        PlatformEvaluatorLock,
    )

    # 1. Create any missing tables (e.g. companies, user_sessions, user_invitations)
    Base.metadata.create_all(bind=engine)

    # Stage 3/5 idempotent column migrations for pre-existing tables
    platform_notification_columns = [
        ("notification_type", "VARCHAR(30) NOT NULL DEFAULT 'ALERT'"),
        ("retry_count", "INTEGER NOT NULL DEFAULT 0"),
        ("max_retries", "INTEGER NOT NULL DEFAULT 3"),
        ("next_retry_at", "TIMESTAMP"),
    ]
    platform_notif_settings_columns = [
        ("smtp_host", "VARCHAR(255)"),
        ("smtp_port", "INTEGER"),
        ("smtp_user", "VARCHAR(255)"),
        ("smtp_password_encrypted", "TEXT"),
        ("smtp_from_email", "VARCHAR(255)"),
        ("smtp_from_name", "VARCHAR(120)"),
        ("smtp_tls", "BOOLEAN"),
    ]
    company_approval_columns = [
        ("reviewed_at", "TIMESTAMP"),
        ("reviewed_by_id", "INTEGER"),
        ("rejection_reason", "TEXT"),
    ]
    with engine.connect() as conn:
        for col_name, col_def in platform_notification_columns:
            try:
                conn.execute(text(f"ALTER TABLE platform_notifications ADD COLUMN {col_name} {col_def};"))
                conn.commit()
            except Exception:
                conn.rollback()
        for col_name, col_def in platform_notif_settings_columns:
            try:
                conn.execute(text(f"ALTER TABLE platform_notification_settings ADD COLUMN {col_name} {col_def};"))
                conn.commit()
            except Exception:
                conn.rollback()
        for col_name, col_def in company_approval_columns:
            try:
                conn.execute(text(f"ALTER TABLE companies ADD COLUMN {col_name} {col_def};"))
                conn.commit()
            except Exception:
                conn.rollback()

    # Stage 3 idempotent column migrations for pre-existing platform_alerts table
    platform_alert_columns = [
        ("occurrence_count", "INTEGER NOT NULL DEFAULT 1"),
        ("acknowledged_by_id", "INTEGER"),
        ("acknowledged_at", "TIMESTAMP"),
        ("resolved_by_id", "INTEGER"),
        ("resolution_note", "TEXT"),
        ("reopened_count", "INTEGER NOT NULL DEFAULT 0"),
        ("reopened_at", "TIMESTAMP"),
        ("related_trace_id", "VARCHAR(64)"),
        ("related_error_fingerprint", "VARCHAR(64)"),
    ]
    with engine.connect() as conn:
        for col_name, col_def in platform_alert_columns:
            try:
                conn.execute(text(f"ALTER TABLE platform_alerts ADD COLUMN {col_name} {col_def};"))
                conn.commit()
            except Exception:
                pass

    applied = 0
    tables = [
        "users",
        "workers",
        "items",
        "work_distributions",
        "work_returns",
        "material_transactions",
        "money_transactions",
        "payment_records",
        "material_ledger_entries",
        "audit_logs",
    ]

    with engine.connect() as conn:
        for tbl in tables:
            try:
                conn.execute(text(f"ALTER TABLE {tbl} ADD COLUMN business_id INTEGER NOT NULL DEFAULT 1;"))
                conn.commit()
                applied += 1
            except Exception:
                pass  # Column already exists

        # Multi-admin columns on users table
        try:
            conn.execute(text("ALTER TABLE users ADD COLUMN is_primary_admin BOOLEAN NOT NULL DEFAULT 0;"))
            conn.commit()
        except Exception:
            pass

        try:
            conn.execute(text("ALTER TABLE users ADD COLUMN authorized_by_id INTEGER;"))
            conn.commit()
        except Exception:
            pass

        # User & Account Protection columns on users table
        # Existing legacy rows default to verified (1) so existing accounts stay active
        user_protection_columns = [
            ("is_email_verified", "BOOLEAN NOT NULL DEFAULT 1"),
            ("is_phone_verified", "BOOLEAN NOT NULL DEFAULT 1"),
            ("failed_login_attempts", "INTEGER NOT NULL DEFAULT 0"),
            ("login_locked_until", "TIMESTAMP"),
            ("last_login_user_agent", "VARCHAR(255)"),
            ("mfa_enabled", "BOOLEAN NOT NULL DEFAULT 0"),
        ]
        for col_name, col_type in user_protection_columns:
            try:
                conn.execute(text(f"ALTER TABLE users ADD COLUMN {col_name} {col_type};"))
                conn.commit()
            except Exception:
                pass

        # Purpose column on password_reset_otps
        try:
            conn.execute(text("ALTER TABLE password_reset_otps ADD COLUMN purpose VARCHAR(30) NOT NULL DEFAULT 'password_reset';"))
            conn.commit()
        except Exception:
            pass

        # Financial Protection audit columns
        financial_columns = [
            ("payment_records", "disbursed_by_id", "INTEGER"),
            ("money_transactions", "reversed_by_id", "INTEGER"),
            ("money_transactions", "reversed_by_name", "VARCHAR(100)"),
            ("money_transactions", "reversed_at", "TIMESTAMP"),
            ("money_transactions", "corrected_from_code", "VARCHAR(50)"),
        ]
        for tbl_name, col_name, col_type in financial_columns:
            try:
                conn.execute(text(f"ALTER TABLE {tbl_name} ADD COLUMN {col_name} {col_type};"))
                conn.commit()
            except Exception:
                pass

        # Add Company Protection & Operational Rules Columns
        company_columns = [
            ("gst_number", "VARCHAR(50)"),
            ("suspension_reason", "TEXT"),
            ("suspended_at", "TIMESTAMP"),
            ("suspended_by_id", "INTEGER"),
            ("operating_hours_start", "VARCHAR(10) DEFAULT '08:00'"),
            ("operating_hours_end", "VARCHAR(10) DEFAULT '20:00'"),
            ("operating_days", "VARCHAR(100) DEFAULT 'Mon,Tue,Wed,Thu,Fri,Sat'"),
            ("allow_manager_weekend_access", "BOOLEAN DEFAULT 0"),
            ("timezone", "VARCHAR(50) DEFAULT 'Asia/Kolkata'"),
            ("is_deleted", "BOOLEAN DEFAULT 0"),
            ("deleted_at", "TIMESTAMP"),
            ("deleted_by_id", "INTEGER"),
        ]
        for col_name, col_type in company_columns:
            try:
                conn.execute(text(f"ALTER TABLE companies ADD COLUMN {col_name} {col_type};"))
                conn.commit()
            except Exception:
                pass

        # Seed Default Company 1 ('Vinchhi Bandhej') ONLY in SQLite dev / automated test environments
        if os.getenv("TESTING") == "1" or str(engine.url).startswith("sqlite"):
            try:
                comp_exists = conn.execute(text("SELECT COUNT(*) FROM companies WHERE id = 1;")).scalar()
                if not comp_exists:
                    conn.execute(text("""
                        INSERT INTO companies (id, code, name, legal_name, owner_admin_id, status, created_at, updated_at)
                        VALUES (1, 'COMP-0001', 'Vinchhi Bandhej', 'Vinchhi Bandhej Creations', 1, 'Active', datetime('now'), datetime('now'));
                    """))
                    conn.commit()
            except Exception as ce:
                conn.rollback()
                logger.debug(f"Default company seed notice: {ce}")

            # Ensure Admin Bhavna Mehta (id=1) is marked as primary admin for Company 1
            try:
                conn.execute(text("UPDATE users SET is_primary_admin = 1, business_id = 1 WHERE id = 1;"))
                conn.execute(text("UPDATE users SET business_id = 1 WHERE business_id IS NULL;"))
                conn.commit()
            except Exception:
                conn.rollback()

        # Migrate legacy WRK-XXXX serial numbers to company initials format: e.g. VB-1, PB-1
        try:
            import re
            from app.services.worker_service import WorkerService
            companies_res = conn.execute(text("SELECT id, name FROM companies;")).fetchall()
            for comp_id, comp_name in companies_res:
                prefix = WorkerService.compute_company_prefix(comp_name)
                legacy_workers = conn.execute(
                    text("SELECT id, serial_number FROM workers WHERE business_id = :cid AND serial_number LIKE 'WRK-%' ORDER BY id ASC;"),
                    {"cid": comp_id}
                ).fetchall()
                for w_id, w_sn in legacy_workers:
                    matches = re.findall(r"\d+", w_sn)
                    num = int(matches[-1]) if matches else w_id
                    new_sn = f"{prefix}-{num}"
                    conn.execute(
                        text("UPDATE workers SET serial_number = :new_sn WHERE id = :w_id;"),
                        {"new_sn": new_sn, "w_id": w_id}
                    )
            conn.commit()
        except Exception as we:
            conn.rollback()
            logger.debug(f"Worker serial number migration notice: {we}")

        # Email verification column on platform_users (unverified existing accounts must verify)
        try:
            conn.rollback()
            conn.execute(text("ALTER TABLE platform_users ADD COLUMN is_email_verified BOOLEAN NOT NULL DEFAULT FALSE;"))
            conn.commit()
        except Exception:
            conn.rollback()

    return applied


def ensure_database_indexes(engine: Engine) -> int:
    """
    Idempotently creates high-performance composite indexes across core tables.
    Safe to run repeatedly on SQLite and PostgreSQL.
    Returns the count of indexes processed.
    """
    # 1. Ensure multi-tenant schema & default company
    try:
        ensure_multi_tenant_schema(engine)
    except Exception as me:
        logger.debug(f"Multi-tenant schema notice: {me}")

    # 2. Ensure optimistic locking version columns
    try:
        ensure_version_columns(engine)
    except Exception as e:
        logger.debug(f"Version column check notice: {e}")

    applied = 0
    with engine.connect() as conn:
        for idx_sql in INDEX_DEFINITIONS:
            try:
                conn.execute(text(idx_sql))
                conn.commit()
                applied += 1
            except Exception as e:
                # Log non-fatal error (e.g. index already exists with different casing)
                logger.debug(f"Index execution notice: {e}")

    # 3. Ensure database-level integrity & cross-company constraints
    try:
        ensure_database_constraints(engine)
    except Exception as ce:
        logger.debug(f"Database constraint notice: {ce}")

    logger.info(f"Verified {applied} database performance indexes successfully.")
    return applied


def ensure_database_constraints(engine: Engine) -> int:
    """
    Idempotently installs database-level triggers/constraints to prevent:
    1. Invalid negative quantities or invalid business_id values.
    2. Cross-company records (e.g., a WorkDistribution, PaymentRecord, or MoneyTransaction
       referencing a Worker from a different company).
    Works cleanly on SQLite and PostgreSQL without deleting or altering existing valid records.
    """
    applied = 0
    dialect = engine.dialect.name

    if dialect == "sqlite":
        sqlite_triggers = [
            """
            CREATE TRIGGER IF NOT EXISTS trg_workers_valid_business_insert
            BEFORE INSERT ON workers
            FOR EACH ROW
            WHEN NEW.business_id IS NULL OR NEW.business_id < 1 OR NEW.pending_pieces < 0
            BEGIN
                SELECT RAISE(ABORT, 'DB Constraint Violation: Invalid business_id or negative pending_pieces on workers.');
            END;
            """,
            """
            CREATE TRIGGER IF NOT EXISTS trg_work_dist_cross_company_insert
            BEFORE INSERT ON work_distributions
            FOR EACH ROW
            WHEN NEW.quantity_issued <= 0
              OR NEW.quantity_pending < 0
              OR NEW.rate_per_piece < 0
              OR EXISTS (
                  SELECT 1 FROM workers w
                  WHERE w.id = NEW.worker_id AND w.business_id != NEW.business_id
              )
            BEGIN
                SELECT RAISE(ABORT, 'DB Constraint Violation: Invalid quantities or cross-company worker reference in work_distributions.');
            END;
            """,
            """
            CREATE TRIGGER IF NOT EXISTS trg_payment_records_cross_company_insert
            BEFORE INSERT ON payment_records
            FOR EACH ROW
            WHEN NEW.amount <= 0
              OR EXISTS (
                  SELECT 1 FROM workers w
                  WHERE w.id = NEW.worker_id AND w.business_id != NEW.business_id
              )
            BEGIN
                SELECT RAISE(ABORT, 'DB Constraint Violation: Invalid payment amount or cross-company worker reference in payment_records.');
            END;
            """,
            """
            CREATE TRIGGER IF NOT EXISTS trg_money_txns_cross_company_insert
            BEFORE INSERT ON money_transactions
            FOR EACH ROW
            WHEN NEW.credit_amount < 0
              OR NEW.debit_amount < 0
              OR EXISTS (
                  SELECT 1 FROM workers w
                  WHERE w.id = NEW.worker_id AND w.business_id != NEW.business_id
              )
            BEGIN
                SELECT RAISE(ABORT, 'DB Constraint Violation: Invalid amounts or cross-company worker reference in money_transactions.');
            END;
            """,
            """
            CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_update
            BEFORE UPDATE ON audit_logs
            FOR EACH ROW
            BEGIN
                SELECT RAISE(ABORT, 'DB Constraint Violation: Audit logs are immutable and cannot be modified.');
            END;
            """,
            """
            CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_delete
            BEFORE DELETE ON audit_logs
            FOR EACH ROW
            BEGIN
                SELECT RAISE(ABORT, 'DB Constraint Violation: Audit logs are immutable and cannot be deleted.');
            END;
            """,
        ]
        with engine.connect() as conn:
            for sql in sqlite_triggers:
                try:
                    conn.execute(text(sql))
                    conn.commit()
                    applied += 1
                except Exception as e:
                    logger.debug(f"Constraint trigger notice: {e}")
    else:
        # PostgreSQL CHECK constraints & audit log immutability trigger (idempotent)
        pg_constraints = [
            "ALTER TABLE workers ADD CONSTRAINT chk_workers_nonneg_pending CHECK (pending_pieces >= 0);",
            "ALTER TABLE work_distributions ADD CONSTRAINT chk_dist_valid_qty CHECK (quantity_issued > 0 AND quantity_pending >= 0 AND rate_per_piece >= 0);",
            "ALTER TABLE payment_records ADD CONSTRAINT chk_pay_pos_amount CHECK (amount > 0);",
            "ALTER TABLE money_transactions ADD CONSTRAINT chk_mtx_nonneg_amt CHECK (credit_amount >= 0 AND debit_amount >= 0);",
            """
            CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
            RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'Audit logs are immutable and cannot be modified or deleted.';
            END;
            $$ LANGUAGE plpgsql;
            """,
            """
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_trigger WHERE tgname = 'trg_audit_logs_immutable'
                ) THEN
                    CREATE TRIGGER trg_audit_logs_immutable
                    BEFORE UPDATE OR DELETE ON audit_logs
                    FOR EACH ROW
                    EXECUTE FUNCTION prevent_audit_log_mutation();
                END IF;
            END;
            $$;
            """,
        ]
        with engine.connect() as conn:
            for sql in pg_constraints:
                try:
                    conn.execute(text(sql))
                    conn.commit()
                    applied += 1
                except Exception:
                    conn.rollback()

    return applied


def paginate_query(
    query: Query,
    page: int = 1,
    page_size: int = 50,
    max_page_size: int = 500
) -> Dict[str, Any]:
    """
    Scalable pagination helper for handling tens of thousands or millions of records.
    Prevents memory exhaustion and runaway unbounded queries.
    """
    page = max(1, page)
    page_size = min(max(1, page_size), max_page_size)

    total_count = query.order_by(None).count()
    total_pages = (total_count + page_size - 1) // page_size if total_count > 0 else 1

    items = query.offset((page - 1) * page_size).limit(page_size).all()

    return {
        "items": items,
        "total": total_count,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "has_next": page < total_pages,
        "has_prev": page > 1,
    }
