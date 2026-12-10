import hashlib
from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey
from app.database.session import Base


class MfaChallenge(Base):
    """
    Dedicated, single-use, expiring MFA login challenge.
    Completely separate from PasswordResetOTP so authentication and password recovery never mix.
    """
    __tablename__ = "mfa_challenges"

    id = Column(Integer, primary_key=True, index=True)
    challenge_token = Column(String(128), unique=True, index=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code_hash = Column(String(128), nullable=False)
    attempts = Column(Integer, default=0, nullable=False)
    max_attempts = Column(Integer, default=5, nullable=False)
    is_used = Column(Boolean, default=False, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    @staticmethod
    def hash_code(challenge_token: str, code: str) -> str:
        """Computes SHA-256 hash of the 6-digit MFA code salted with the challenge token."""
        return hashlib.sha256(f"bandhsetu_mfa_{challenge_token}_{code.strip()}".encode("utf-8")).hexdigest()

    def is_expired(self) -> bool:
        return datetime.utcnow() > self.expires_at
