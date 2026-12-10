import os
os.environ["TESTING"] = "1"

import pytest
from datetime import datetime, date
from fastapi import HTTPException, Response, status
from starlette.requests import Request

from app.database.session import SessionLocal
from app.models.user import User
from app.models.worker import Worker
from app.models.item import Item
from app.models.audit_log import AuditLog
from app.core.rate_limiter import limiter
from app.api.deps import require_admin
from app.api.v1.endpoints.auth import register_company
from app.api.v1.endpoints.workers import (
    register_worker,
    get_worker_profile,
    get_work_distribution,
    get_material_ledger,
    issue_work_consignment,
)
from app.api.v1.endpoints.items import create_item, update_item
from app.api.v1.endpoints.distributions import (
    give_work,
    receive_work,
    block_production_record_mutation,
)
from app.schemas.auth import CompanyRegisterRequest
from app.schemas.worker import WorkerCreate
from app.schemas.item import ItemCreate, ItemUpdate
from app.schemas.distribution import WorkDistributionCreate, WorkReturnCreate


def make_request():
    return Request({"type": "http", "client": ("127.0.0.1", 53000), "headers": []})


@pytest.fixture
def db_session():
    limiter.reset()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _create_company_and_users(db_session, company_name: str, tag: str):
    req = make_request()
    ts = datetime.now().strftime("%H%M%S%f")
    reg_res = register_company(
        CompanyRegisterRequest(
            company_name=f"{company_name} {ts}",
            legal_name=f"{company_name} Legal",
            full_name=f"Admin {tag}",
            email=f"art_adm_{tag}_{ts}@test.com",
            phone=f"+9195{ts[:8]}",
            password="Password@123",
        ),
        req,
        db_session,
    )
    admin = db_session.query(User).filter(User.id == reg_res.user_id).first()
    manager = User(
        business_id=admin.business_id,
        email=f"art_mgr_{tag}_{ts}@test.com",
        phone=f"+9196{ts[:8]}",
        full_name=f"Manager {tag}",
        hashed_password="x",
        role="manager",
        is_active=True,
        is_locked=False,
        access_start_time="00:00",
        access_end_time="23:59",
    )
    db_session.add(manager)
    db_session.commit()
    db_session.refresh(manager)
    return admin, manager


def test_unique_artisan_ids_and_duplicate_prevention(db_session):
    """1, 2 & 3: Company ownership, globally unique Artisan IDs even with same initials, and duplicate prevention."""
    admin_a, _ = _create_company_and_users(db_session, "Paradise Bandhani", "pa")
    admin_b, _ = _create_company_and_users(db_session, "Patel Bandhej", "pb")

    ts = datetime.now().strftime("%H%M%S%f")
    w_a = register_worker(
        WorkerCreate(full_name="Meenaben", phone=f"+9198{ts[:8]}", town="Jamnagar"),
        current_user=admin_a,
        db=db_session,
    )
    assert w_a.business_id == admin_a.business_id
    assert w_a.serial_number.startswith("PB")

    # Company B also has initials PB; serial_number must still be globally unique without IntegrityError
    w_b = register_worker(
        WorkerCreate(full_name="Hansaben", phone=f"+9197{ts[:8]}", town="Bhuj"),
        current_user=admin_b,
        db=db_session,
    )
    assert w_b.business_id == admin_b.business_id
    assert w_b.serial_number != w_a.serial_number

    # Accidental duplicate artisan in Company A (same 10-digit phone with/without +91) must be rejected
    with pytest.raises(HTTPException) as exc_dup:
        register_worker(
            WorkerCreate(full_name="Meenaben Duplicate", phone=ts[:8].rjust(10, "9") if False else f"98{ts[:8]}", town="Jamnagar"),
            current_user=admin_a,
            db=db_session,
        )
    assert exc_dup.value.status_code == status.HTTP_400_BAD_REQUEST
    assert "duplicate artisan prevented" in exc_dup.value.detail.lower()


def test_historical_price_snapshot_piece_tracking_and_immutability(db_session):
    """4, 5 & 6: Historical price snapshot, piece tracking (issued/returned/rejected/pending), and immutability."""
    admin, manager = _create_company_and_users(db_session, "Snapshot Co", "snap")
    req = make_request()
    ts = datetime.now().strftime("%H%M%S%f")

    worker = register_worker(
        WorkerCreate(full_name="Gitaben", phone=f"+9196{ts[:8]}", town="Anjar"),
        current_user=manager,
        db=db_session,
    )
    item = create_item(
        ItemCreate(item_name="Gajji Silk Saree", item_code=f"GSS-{ts[:6]}", price_per_piece=300.0, is_active=True),
        admin_user=admin,
        db=db_session,
    )

    # Issue 20 pieces at ₹300/pc
    dist = give_work(
        WorkDistributionCreate(
            worker_id=worker.id,
            item_id=item.id,
            knot_style="Ekdali",
            quantity_issued=20,
        ),
        request=req,
        response=Response(),
        db=db_session,
        current_user=manager,
    )
    assert float(dist.rate_per_piece) == 300.0
    assert dist.quantity_issued == 20
    assert dist.quantity_pending == 20

    # Admin updates catalogue price to ₹450/pc
    update_item(
        item_id=item.id,
        data=ItemUpdate(price_per_piece=450.0),
        admin_user=admin,
        db=db_session,
    )

    # Receive 12 accepted + 2 rejected pieces -> pending must be 6, rate_per_piece MUST stay ₹300!
    ret = receive_work(
        WorkReturnCreate(
            distribution_id=dist.id,
            quantity_returned=12,
            quantity_rejected=2,
        ),
        request=req,
        response=Response(),
        db=db_session,
        current_user=manager,
    )
    db_session.refresh(dist)
    assert float(dist.rate_per_piece) == 300.0
    assert float(ret.completed_work_value) == 12 * 300.0
    assert dist.quantity_issued == 20
    assert dist.quantity_returned == 12
    assert dist.quantity_rejected == 2
    assert dist.quantity_pending == 6

    # Direct editing or deletion of historical distribution/return is blocked (403)
    with pytest.raises(HTTPException) as exc_tamper:
        block_production_record_mutation(dist.id, req, db_session, admin)
    assert exc_tamper.value.status_code == status.HTTP_403_FORBIDDEN


def test_restrict_sensitive_payment_info_and_cross_company_manager_access(db_session):
    """7 & 8: Restrict sensitive artisan payment info from Managers & block cross-company Manager access."""
    admin1, manager1 = _create_company_and_users(db_session, "Alpha Bandhani", "c1")
    admin2, manager2 = _create_company_and_users(db_session, "Beta Bandhani", "c2")
    ts = datetime.now().strftime("%H%M%S%f")

    worker2 = register_worker(
        WorkerCreate(full_name="Company 2 Artisan", phone=f"+9191{ts[:8]}", town="Mandvi"),
        current_user=admin2,
        db=db_session,
    )

    # 7: Manager CANNOT access Admin-only sensitive payment/earnings endpoints
    with pytest.raises(HTTPException) as exc_pay:
        require_admin(manager1)
    assert exc_pay.value.status_code == status.HTTP_403_FORBIDDEN

    # 8: Manager of Company 1 CANNOT access Company 2's artisan profile, distributions, or material ledger
    with pytest.raises(HTTPException) as exc_prof:
        get_worker_profile(worker_id=worker2.id, current_user=manager1, db=db_session)
    assert exc_prof.value.status_code == 404

    with pytest.raises(HTTPException) as exc_dist:
        get_work_distribution(worker_id=worker2.id, current_user=manager1, db=db_session)
    assert exc_dist.value.status_code == 404

    with pytest.raises(HTTPException) as exc_mat:
        get_material_ledger(worker_id=worker2.id, current_user=manager1, db=db_session)
    assert exc_mat.value.status_code == 404
