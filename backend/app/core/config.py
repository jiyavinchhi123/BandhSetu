from pathlib import Path
from typing import List, Union, Optional
from pydantic import field_validator, AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_SQLITE_PATH = (BACKEND_DIR / "bandhej_dev.db").as_posix()


class Settings(BaseSettings):
    # App Environment: supports APP_ENV or ENVIRONMENT
    ENVIRONMENT: str = Field(
        default="development",
        validation_alias=AliasChoices("APP_ENV", "ENVIRONMENT")
    )
    DEBUG: bool = True
    PROJECT_NAME: str = "BandhSetu — Smarter Bandhej Management API"
    VERSION: str = "1.0.0"
    API_V1_STR: str = "/api/v1"

    # CORS: supports CORS_ORIGINS or BACKEND_CORS_ORIGINS (plain URL, comma-separated, or JSON list)
    BACKEND_CORS_ORIGINS: Union[List[str], str] = Field(
        default=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:3000",
        ],
        validation_alias=AliasChoices("CORS_ORIGINS", "BACKEND_CORS_ORIGINS")
    )

    @field_validator("BACKEND_CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str):
            if v.startswith("["):
                import json
                try:
                    return json.loads(v)
                except Exception:
                    pass
            return [i.strip() for i in v.split(",") if i.strip()]
        elif isinstance(v, list):
            return v
        raise ValueError(v)

    # Database URL: Supports SQLite in dev, PostgreSQL/Supabase in production
    DATABASE_URL: str = f"sqlite:///{DEFAULT_SQLITE_PATH}"

    @property
    def normalized_database_url(self) -> str:
        url = self.DATABASE_URL
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql://", 1)
        return url

    # JWT Authentication & Security
    JWT_SECRET_KEY: str = "bandhej-super-secret-key-change-in-production-min32chars"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 30  # 30 days
    SESSION_INACTIVITY_TIMEOUT_MINUTES: int = 60 * 24 * 30  # Auto-expire inactive sessions after 30 days (1 month)
    INVITATION_EXPIRE_HOURS: int = 48  # User invitations expire after 48 hours
    MAX_FAILED_LOGIN_ATTEMPTS: int = 5  # Lock login temporarily after 5 consecutive failures
    LOGIN_LOCKOUT_MINUTES: int = 15  # 15-minute cooldown after brute-force lockout

    # Supabase Configuration
    SUPABASE_URL: str = "https://placeholder-supabase-id.supabase.co"
    SUPABASE_ANON_KEY: str = Field(
        default="placeholder-supabase-anon-key",
        validation_alias=AliasChoices("SUPABASE_ANON_KEY", "SUPABASE_KEY")
    )
    SUPABASE_SERVICE_ROLE_KEY: Optional[str] = None
    SUPABASE_JWT_SECRET: str = "placeholder-jwt-secret-min-32-chars-long"

    # Regional & Business Settings
    DEFAULT_CURRENCY: str = "INR"
    TIMEZONE: str = "Asia/Kolkata"

    # Persistent Telemetry & Operational Alerting (Developer Dashboard Stage 2)
    TELEMETRY_FLUSH_INTERVAL_SECONDS: int = 15
    TELEMETRY_RETENTION_DAYS: int = 30
    HEALTH_CHECK_RETENTION_DAYS: int = 14
    ALERT_ERROR_RATE_THRESHOLD_PCT: float = 5.0
    ALERT_LATENCY_THRESHOLD_MS: float = 500.0
    ALERT_REPEATED_ERROR_THRESHOLD: int = 5
    ALERT_COOLDOWN_MINUTES: int = 15
    PLATFORM_ALERT_EMAILS: Optional[str] = None
    EXTERNAL_MONITOR_SECRET: Optional[str] = None
    REQUIRE_COMPANY_APPROVAL: bool = False
    FRONTEND_URL: str = Field(
        default="http://localhost:5173",
        validation_alias=AliasChoices("FRONTEND_URL", "APP_BASE_URL", "PUBLIC_APP_URL"),
    )
    NOTIFY_OWNER_ON_COMPANY_REG: bool = True

    # SMTP Email Configuration (100% Free Lifetime Email OTP Delivery)
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: Optional[str] = None
    SMTP_PASSWORD: Optional[str] = None
    SMTP_FROM_EMAIL: Optional[str] = None
    SMTP_FROM_NAME: str = "BandhSetu Security"
    SMTP_TLS: bool = True
    SMTP_SSL: bool = False

    # Default Manager Access Timings in IST (24-hour HH:MM format)
    DEFAULT_MANAGER_START_TIME: str = "09:00"  # 09:00 AM IST
    DEFAULT_MANAGER_END_TIME: str = "20:00"    # 08:00 PM IST

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"
    )


settings = Settings()
