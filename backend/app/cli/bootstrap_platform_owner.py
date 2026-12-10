"""
One-time CLI bootstrap for creating the first PLATFORM_OWNER account.
Usage:
    python -m app.cli.bootstrap_platform_owner
No hardcoded passwords or public registration routes exist.
"""
import os
import sys
import getpass
from sqlalchemy.orm import Session

from app.database.session import SessionLocal, engine
from app.database.indexes import ensure_database_indexes
from app.core.security import hash_password
from app.models.platform_user import PlatformUser, PLATFORM_OWNER_ROLE
from app.services.access_control_service import access_control_service


def bootstrap_platform_owner(
    db: Session,
    email: str,
    full_name: str,
    password: str,
    mark_email_verified: bool = False,
) -> PlatformUser:
    """Creates the initial PLATFORM_OWNER if none exists; aborts if already bootstrapped."""
    existing_owner = db.query(PlatformUser).filter(PlatformUser.role == PLATFORM_OWNER_ROLE).first()
    if existing_owner:
        raise RuntimeError("Bootstrap aborted: A PLATFORM_OWNER account already exists.")

    clean_email = email.strip().lower()
    if "@" not in clean_email or len(clean_email) < 5:
        raise ValueError("Valid email address is required.")
    if len(password.strip()) < 12:
        raise ValueError("Platform owner password must be at least 12 characters long.")

    owner = PlatformUser(
        email=clean_email,
        full_name=full_name.strip(),
        hashed_password=hash_password(password.strip()),
        role=PLATFORM_OWNER_ROLE,
        permissions_json='["*"]',
        is_active=True,
        is_locked=False,
        is_email_verified=mark_email_verified,
        token_version=1,
    )
    db.add(owner)
    db.commit()
    db.refresh(owner)

    if not mark_email_verified:
        from app.services.email_verification_service import EmailVerificationService
        EmailVerificationService.issue_and_send_verification(
            db,
            user_type="platform",
            user_id=owner.id,
            email=owner.email,
            full_name=owner.full_name,
        )

    access_control_service.log_audit(
        db=db,
        action="PLATFORM_OWNER_BOOTSTRAPPED",
        user_email=owner.email,
        user_role=PLATFORM_OWNER_ROLE,
        details=f"Initial PLATFORM_OWNER bootstrapped via CLI: {owner.email}.",
        business_id=0,
    )
    return owner


def main():
    ensure_database_indexes(engine)
    db = SessionLocal()
    try:
        if "--verify-owner" in sys.argv:
            target_email = os.getenv("BOOTSTRAP_OWNER_EMAIL") or input("Existing Platform Owner Email to Verify: ")
            clean = target_email.strip().lower()
            owner = db.query(PlatformUser).filter(
                PlatformUser.role == PLATFORM_OWNER_ROLE,
                PlatformUser.email.ilike(clean),
            ).first()
            if not owner:
                raise RuntimeError(f"No PLATFORM_OWNER found for {clean}")
            owner.is_email_verified = True
            db.commit()
            access_control_service.log_audit(
                db=db,
                action="PLATFORM_OWNER_EMAIL_VERIFIED_CLI",
                user_email=owner.email,
                user_role=PLATFORM_OWNER_ROLE,
                details=f"Existing PLATFORM_OWNER email verified via secure CLI migration: {owner.email}.",
                business_id=0,
            )
            print(f"[OK] Verified existing PLATFORM_OWNER email: {owner.email} (id={owner.id})")
            return

        email = os.getenv("BOOTSTRAP_OWNER_EMAIL") or input("Platform Owner Email: ")
        full_name = os.getenv("BOOTSTRAP_OWNER_NAME") or input("Platform Owner Full Name: ")
        password = os.getenv("BOOTSTRAP_OWNER_PASSWORD") or getpass.getpass("Platform Owner Password (min 12 chars): ")
        owner = bootstrap_platform_owner(db, email=email, full_name=full_name, password=password)
        print(f"[OK] Bootstrapped PLATFORM_OWNER: {owner.email} (id={owner.id}) — verification email dispatched.")
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    main()
