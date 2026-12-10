import hashlib
from datetime import datetime
from sqlalchemy import Boolean, Column, DateTime, Integer, String
from app.database.session import Base


class EmailVerificationToken(Base):
    """
    Single-use, time-limited, SHA-256 hashed email verification tokens
    shared cleanly across Company Users ('company') and Platform Users ('platform').
    Plaintext tokens are never stored in the database.
    """

    __tablename__ = "email_verification_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_type = Column(String(20), nullable=False, index=True)  # "company" | "platform"
    user_id = Column(Integer, nullable=False, index=True)
    email = Column(String(255), nullable=False, index=True)
    token_hash = Column(String(64), unique=True, nullable=False, index=True)
    is_used = Column(Boolean, default=False, nullable=False)
    used_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    @staticmethod
    def hash_token(raw_token: str) -> str:
        return hashlib.sha256((raw_token or "").encode("utf-8")).hexdigest()

    def is_expired(self) -> bool:
        return datetime.utcnow() > self.expires_at
