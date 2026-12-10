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
        token_version=1,
    )
    db.add(owner)
    db.commit()
    db.refresh(owner)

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
        email = os.getenv("BOOTSTRAP_OWNER_EMAIL") or input("Platform Owner Email: ")
        full_name = os.getenv("BOOTSTRAP_OWNER_NAME") or input("Platform Owner Full Name: ")
        password = os.getenv("BOOTSTRAP_OWNER_PASSWORD") or getpass.getpass("Platform Owner Password (min 12 chars): ")
        owner = bootstrap_platform_owner(db, email=email, full_name=full_name, password=password)
        print(f"[OK] Bootstrapped PLATFORM_OWNER: {owner.email} (id={owner.id})")
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    main()
