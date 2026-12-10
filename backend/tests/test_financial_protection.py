import os
os.environ["TESTING"] = "1"

import pytest
from datetime import datetime
from fastapi import HTTPException, Response, status
from starlette.requests import Request

from app.database.session import SessionLocal
from app.models.user import User
from app.models.worker import Worker
from app.models.payment_record import PaymentRecord
from app.models.money_transaction import MoneyTransaction
from app.models.audit_log import AuditLog
from app.core.rate_limiter import limiter
from app.core.idempotency import idempotency_engine
from app.api.deps import require_admin
from app.api.v1.endpoints.auth import register_company
from app.api.v1.endpoints.payments import (
    record_advance,
    record_payout,
    get_money_ledger,
    reverse_money_transaction,
    correct_money_transaction,
    block_financial_edit,
    block_financial_delete,
    download_statement_csv,
)
from app.api.v1.endpoints.analytics import export_report_csv
from app.schemas.auth import CompanyRegisterRequest
from app.schemas.payment import (
    AdvanceCreateRequest,
    PayoutCreateRequest,
    FinancialReversalRequest,
    FinancialCorrectionRequest,
)


def make_request(headers=None):
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "client": ("127.0.0.1", 52000), "headers": raw_headers})


@pytest.fixture
def db_session():
    limiter.reset()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _setup_company_admin_and_worker(db_session, tag: str):
    req_http = make_request()
    ts = datetime.now().strftime("%H%M%S%f")
    reg_res = register_company(
        CompanyRegisterRequest(
            company_name=f"FinCo {tag} {ts}",
            legal_name=f"FinCo Legal {tag}",
            full_name=f"Admin {tag}",
            email=f"fin_admin_{tag}_{ts}@test.com",
            phone=f"+9193{ts[:8]}",
            password="Password@123",
        ),
        req_http,
        db_session,
    )
    admin = db_session.query(User).filter(User.id == reg_res.user_id).first()

    worker = Worker(
        business_id=admin.business_id,
        serial_number=f"FIN-{tag}-{ts}",
        full_name=f"Artisan {tag}",
        phone=f"+9194{ts[:8]}",
        town="Jamnagar",
        status="Active",
        total_earned=2000.0,
        payable_balance=2000.0,
    )
    db_session.add(worker)
    db_session.commit()
    db_session.refresh(worker)
    return admin, worker


def test_immutability_block_direct_edit_and_delete(db_session):
    """1 & 3: Never allow unauthorized editing or silent deletion of financial entries."""
    admin, worker = _setup_company_admin_and_worker(db_session, "immut")
    req_http = make_request()

    # Record a valid payout
    resp = Response()
    txn = record_payout(
        data=PayoutCreateRequest(
            worker_id=worker.id,
            amount=500.0,
            payment_mode="UPI",
            reference_no=f"UTR-IMM-{datetime.now().strftime('%H%M%S%f')}",
        ),
        request=req_http,
        response=resp,
        db=db_session,
        current_user=admin,
    )

    # Direct edit is blocked (403) and logged
    with pytest.raises(HTTPException) as exc_edit:
        block_financial_edit(txn.id, req_http, db_session, admin)
    assert exc_edit.value.status_code == status.HTTP_403_FORBIDDEN

    # Direct delete is blocked (403) and logged
    with pytest.raises(HTTPException) as exc_del:
        block_financial_delete(txn.id, req_http, db_session, admin)
    assert exc_del.value.status_code == status.HTTP_403_FORBIDDEN

    edit_log = db_session.query(AuditLog).filter(
        AuditLog.user_id == admin.id,
        AuditLog.action == "FINANCIAL_EDIT_ATTEMPT_BLOCKED",
    ).first()
    del_log = db_session.query(AuditLog).filter(
        AuditLog.user_id == admin.id,
        AuditLog.action == "FINANCIAL_DELETE_ATTEMPT_BLOCKED",
    ).first()
    assert edit_log is not None
    assert del_log is not None


def test_reversal_and_correction_entries_preserve_history_and_actor(db_session):
    """2, 4, 6, 8: Reversal & correction entries preserve history, update balance atomically, and record actor."""
    admin, worker = _setup_company_admin_and_worker(db_session, "rev")
    req_http = make_request()

    # 1. Record payout of 600 (Balance: 2000 -> 1400)
    resp = Response()
    txn1 = record_payout(
        data=PayoutCreateRequest(
            worker_id=worker.id,
            amount=600.0,
            payment_mode="Cash",
            reference_no=f"CASH-REV-{datetime.now().strftime('%H%M%S%f')}",
        ),
        request=req_http,
        response=resp,
        db=db_session,
        current_user=admin,
    )
    db_session.refresh(worker)
    assert float(worker.payable_balance) == 1400.0
    assert txn1.recorded_by_id == admin.id
    assert txn1.recorded_by_name == admin.full_name

    # 2. Reverse txn1 -> Balance restored atomically to 2000, actor recorded
    rev_txn = reverse_money_transaction(
        txn_id=txn1.id,
        req=FinancialReversalRequest(reason="Wrong worker selected"),
        db=db_session,
        current_user=admin,
    )
    db_session.refresh(worker)
    assert float(worker.payable_balance) == 2000.0
    assert rev_txn.is_reversed is True
    assert rev_txn.reversed_by_id == admin.id
    assert rev_txn.reversed_by_name == admin.full_name
    assert rev_txn.reversed_at is not None

    # 3. Record advance of 800 (Balance: 2000 -> 1200), then correct it to 500 -> Balance becomes 1500
    txn2 = record_advance(
        data=AdvanceCreateRequest(
            worker_id=worker.id,
            amount=800.0,
            payment_mode="Cash",
            reference_no=f"ADV-CORR-{datetime.now().strftime('%H%M%S%f')}",
        ),
        request=req_http,
        response=Response(),
        db=db_session,
        current_user=admin,
    )
    db_session.refresh(worker)
    assert float(worker.payable_balance) == 1200.0

    corr_txn = correct_money_transaction(
        txn_id=txn2.id,
        req=FinancialCorrectionRequest(
            reason="Typo in cash voucher (800 -> 500)",
            corrected_amount=500.0,
            payment_mode="Cash",
        ),
        db=db_session,
        current_user=admin,
    )
    db_session.refresh(worker)
    db_session.refresh(txn2)
    assert float(worker.payable_balance) == 1500.0
    assert txn2.is_reversed is True
    assert txn2.reversed_by_id == admin.id
    assert corr_txn.corrected_from_code == txn2.transaction_code
    assert float(corr_txn.debit_amount) == 500.0

    # Complete history is preserved (original + reversal + original2 + reversal2 + corrected)
    ledger = get_money_ledger(worker_id=worker.id, db=db_session, current_user=admin)
    assert len(ledger.transactions) == 5


def test_duplicate_payment_and_idempotency_prevention(db_session):
    """5: Prevent duplicate payments via reference number and Idempotency-Key."""
    admin, worker = _setup_company_admin_and_worker(db_session, "dup")
    utr = f"UTR-DUP-{datetime.now().strftime('%H%M%S%f')}"
    idem_key = f"idem-test-{datetime.now().strftime('%H%M%S%f')}"

    req1 = make_request({"Idempotency-Key": idem_key})
    resp1 = Response()
    first = record_payout(
        data=PayoutCreateRequest(worker_id=worker.id, amount=400.0, payment_mode="UPI", reference_no=utr),
        request=req1,
        response=resp1,
        db=db_session,
        current_user=admin,
    )

    # Same Idempotency-Key replays cached response without deducting balance again
    resp2 = Response()
    replay = record_payout(
        data=PayoutCreateRequest(worker_id=worker.id, amount=400.0, payment_mode="UPI", reference_no=utr),
        request=req1,
        response=resp2,
        db=db_session,
        current_user=admin,
    )
    assert replay.id == first.id
    assert resp2.headers.get("X-Idempotent-Replay") == "true"
    db_session.refresh(worker)
    assert float(worker.payable_balance) == 1600.0

    # Different Idempotency-Key with same UTR reference number is rejected (400)
    req3 = make_request({"Idempotency-Key": idem_key + "-new"})
    with pytest.raises(HTTPException) as exc_dup:
        record_payout(
            data=PayoutCreateRequest(worker_id=worker.id, amount=400.0, payment_mode="UPI", reference_no=utr),
            request=req3,
            response=Response(),
            db=db_session,
            current_user=admin,
        )
    assert exc_dup.value.status_code == status.HTTP_400_BAD_REQUEST
    assert "already been recorded" in exc_dup.value.detail


def test_separate_company_ledgers_and_export_authorization(db_session):
    """7 & 9: Separate financial ledgers per company & Admin-only financial export authorization."""
    admin1, worker1 = _setup_company_admin_and_worker(db_session, "co1")
    admin2, worker2 = _setup_company_admin_and_worker(db_session, "co2")
    req_http = make_request()

    # Cross-company ledger view is blocked (404)
    with pytest.raises(HTTPException) as exc_cross:
        get_money_ledger(worker_id=worker2.id, db=db_session, current_user=admin1)
    assert exc_cross.value.status_code == 404

    # Cross-company statement CSV export is blocked (404)
    with pytest.raises(HTTPException) as exc_csv:
        download_statement_csv(worker_id=worker2.id, request=req_http, db=db_session, current_user=admin1)
    assert exc_csv.value.status_code == 404

    # Manager CANNOT export financial statement CSV or financial reports (403)
    manager = User(
        business_id=admin1.business_id,
        email=f"mgr_exp_{datetime.now().strftime('%H%M%S%f')}@test.com",
        full_name="Test Manager",
        hashed_password="x",
        role="manager",
        is_active=True,
    )
    with pytest.raises(HTTPException) as exc_rbac:
        require_admin(manager)
    assert exc_rbac.value.status_code == status.HTTP_403_FORBIDDEN

    # Admin CAN export statement CSV and report CSV, and exports are audit-logged
    csv_resp = download_statement_csv(worker_id=worker1.id, request=req_http, db=db_session, current_user=admin1)
    assert csv_resp.status_code == 200
    rep_resp = export_report_csv(request=req_http, report_type="payments", db=db_session, current_user=admin1)
    assert rep_resp.status_code == 200

    stmt_log = db_session.query(AuditLog).filter(
        AuditLog.user_id == admin1.id,
        AuditLog.action == "FINANCIAL_STATEMENT_EXPORTED",
    ).first()
    rep_log = db_session.query(AuditLog).filter(
        AuditLog.user_id == admin1.id,
        AuditLog.action == "FINANCIAL_REPORT_EXPORTED",
    ).first()
    assert stmt_log is not None
    assert rep_log is not None
