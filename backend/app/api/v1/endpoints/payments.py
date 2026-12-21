from typing import Optional, Annotated
from datetime import date
from io import StringIO
import csv
from fastapi import APIRouter, Depends, Query, Path, status, Response, Request, HTTPException
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models.user import User
from app.api.deps import get_current_user, require_admin, require_manager_or_admin
from app.services.payment_service import PaymentService
from app.services.access_control_service import access_control_service
from app.core.idempotency import idempotency_engine
from app.schemas.payment import (
    AdvanceCreateRequest,
    PayoutCreateRequest,
    MoneyTransactionResponse,
    MoneyLedgerSummary,
    FinancialReversalRequest,
    FinancialCorrectionRequest,
)

router = APIRouter()


@router.post(
    "/advance",
    response_model=MoneyTransactionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record Cash or Digital Advance Taken by Artisan",
)
def record_advance(
    data: AdvanceCreateRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_manager_or_admin),
):
    """
    Records an advance / withdrawal taken by an artisan:
    - Worker-Account Perspective: DEBITs the worker's money ledger
    - Decrements the worker's payable balance
    - Prevents duplicate payments and duplicate reference numbers via Idempotency Engine
    """
    idem_key = request.headers.get("Idempotency-Key") or request.headers.get("X-Idempotency-Key")
    if not idem_key:
        ref_part = (data.reference_no or "").strip()
        raw_sig = f"adv:{data.worker_id}:{data.amount}:{data.payment_mode}:{ref_part}"
        idem_key = f"idem:{current_user.id}:{raw_sig}"

    state, replay = idempotency_engine.check_and_acquire(idem_key)
    if state == "IN_PROGRESS":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A payment request with these exact details is already currently processing. Please wait."
        )
    if state == "REPLAY":
        response.headers["X-Idempotent-Replay"] = "true"
        return replay[1]

    try:
        biz_id = current_user.business_id or 1
        result = PaymentService.record_advance(
            db=db,
            data=data,
            user_id=current_user.id,
            user_name=current_user.full_name,
            business_id=biz_id,
        )
        idempotency_engine.record_success(idem_key, 201, result)
        return result
    except Exception:
        idempotency_engine.release_key(idem_key)
        raise


@router.post(
    "/payout",
    response_model=MoneyTransactionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record Wage Payout (Partial Payment or Full Settlement)",
)
def record_payout(
    data: PayoutCreateRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_manager_or_admin),
):
    """
    Records a wage payout (Cash, UPI, Bank Transfer) to an artisan:
    - Worker-Account Perspective: DEBITs the worker's money ledger
    - Decrements the worker's payable balance
    - Supports full settlement flag
    - Prevents duplicate payments via Idempotency Engine
    """
    idem_key = request.headers.get("Idempotency-Key") or request.headers.get("X-Idempotency-Key")
    if not idem_key:
        ref_part = (data.reference_no or "").strip()
        raw_sig = f"pay:{data.worker_id}:{data.amount}:{data.payment_mode}:{data.is_full_settlement}:{ref_part}"
        idem_key = f"idem:{current_user.id}:{raw_sig}"

    state, replay = idempotency_engine.check_and_acquire(idem_key)
    if state == "IN_PROGRESS":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A payout request with these exact details is already currently processing. Please wait."
        )
    if state == "REPLAY":
        response.headers["X-Idempotent-Replay"] = "true"
        return replay[1]

    try:
        biz_id = current_user.business_id or 1
        result = PaymentService.record_payout(
            db=db,
            data=data,
            user_id=current_user.id,
            user_name=current_user.full_name,
            business_id=biz_id,
        )
        idempotency_engine.record_success(idem_key, 201, result)
        return result
    except Exception:
        idempotency_engine.release_key(idem_key)
        raise


@router.get(
    "/ledger/{worker_id}",
    response_model=MoneyLedgerSummary,
    summary="Get Worker Money Debit-Credit Ledger Summary",
)
def get_money_ledger(
    worker_id: Annotated[int, Path(description="Worker ID")],
    start_date: Annotated[Optional[date], Query(description="Filter by start date")] = None,
    end_date: Annotated[Optional[date], Query(description="Filter by end date")] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_manager_or_admin),
):
    """
    Retrieves the complete Money Debit-Credit Ledger:
    - CREDIT = Accepted work earnings & approved adjustments
    - DEBIT = Advances taken & wage payments made
    - Total Payable = Total Credits - Total Debits
    - Chronological transaction history with running balances
    """
    from app.models.worker import Worker
    biz_id = current_user.business_id or 1
    worker = db.query(Worker).filter(Worker.id == worker_id, Worker.business_id == biz_id).first()
    if not worker:
        raise HTTPException(status_code=404, detail="Worker not found in your company.")

    return PaymentService.get_money_ledger_summary(
        db=db,
        worker_id=worker_id,
        start_date=start_date,
        end_date=end_date,
        business_id=biz_id,
    )


@router.post(
    "/transactions/{txn_id}/reverse",
    response_model=MoneyTransactionResponse,
    summary="Auditable Reversal of Financial Transaction (Admin Only)",
)
def reverse_money_transaction(
    txn_id: Annotated[int, Path(description="Transaction ID")],
    req: FinancialReversalRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    Admin-only auditable reversal of an erroneous financial transaction.
    Never permanently deletes any record; marks as reversed and
    posts a compensating adjustment entry.
    """
    from app.models.money_transaction import MoneyTransaction
    biz_id = current_user.business_id or 1
    txn = db.query(MoneyTransaction).filter(MoneyTransaction.id == txn_id, MoneyTransaction.business_id == biz_id).first()
    if not txn:
        raise HTTPException(status_code=404, detail="Transaction not found in your company.")

    return PaymentService.reverse_money_transaction(
        db=db,
        txn_id=txn_id,
        req=req,
        user_id=current_user.id,
        user_name=current_user.full_name,
        business_id=biz_id,
    )


@router.post(
    "/transactions/{txn_id}/correct",
    response_model=MoneyTransactionResponse,
    summary="Auditable Correction Entry for Financial Transaction (Admin Only)",
)
def correct_money_transaction(
    txn_id: Annotated[int, Path(description="Original Transaction ID")],
    req: FinancialCorrectionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    Admin-only atomic correction workflow: reverses the original transaction
    and posts a new linked correction entry without overwriting or deleting history.
    """
    biz_id = current_user.business_id or 1
    return PaymentService.correct_money_transaction(
        db=db,
        txn_id=txn_id,
        req=req,
        user_id=current_user.id,
        user_name=current_user.full_name,
        business_id=biz_id,
    )


@router.put("/records/{record_id}", summary="Direct Payment Editing Prohibited")
@router.patch("/records/{record_id}", summary="Direct Payment Editing Prohibited")
@router.put("/transactions/{record_id}", summary="Direct Transaction Editing Prohibited")
@router.patch("/transactions/{record_id}", summary="Direct Transaction Editing Prohibited")
def block_financial_edit(
    record_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Explicitly prohibits direct editing/overwriting of financial records."""
    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="FINANCIAL_EDIT_ATTEMPT_BLOCKED",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role,
        ip_address=client_ip,
        details=f"Blocked unauthorized direct edit attempt on financial record #{record_id}."
    )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Direct editing of payment records is prohibited. Use an auditable correction or reversal entry instead."
    )


@router.delete("/records/{record_id}", summary="Financial Record Deletion Prohibited")
@router.delete("/transactions/{record_id}", summary="Financial Transaction Deletion Prohibited")
def block_financial_delete(
    record_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Explicitly prohibits deleting financial entries to preserve complete audit history."""
    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="FINANCIAL_DELETE_ATTEMPT_BLOCKED",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role,
        ip_address=client_ip,
        details=f"Blocked attempt to delete financial record #{record_id}."
    )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Financial entries are immutable and cannot be deleted. Use an auditable reversal entry instead."
    )


@router.get(
    "/statement/{worker_id}/csv",
    summary="Download Worker Account Statement as CSV (Admin Only)",
)
def download_statement_csv(
    worker_id: Annotated[int, Path(description="Worker ID")],
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """
    Generates a downloadable CSV statement of the artisan's Money Ledger.
    Restricted to authorized Admin users and recorded in AuditLog.
    """
    from app.models.worker import Worker
    biz_id = current_user.business_id or 1
    worker = db.query(Worker).filter(Worker.id == worker_id, Worker.business_id == biz_id).first()
    if not worker:
        raise HTTPException(status_code=404, detail="Worker not found in your company.")

    summary = PaymentService.get_money_ledger_summary(db=db, worker_id=worker_id, business_id=biz_id)
    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="FINANCIAL_STATEMENT_EXPORTED",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role,
        ip_address=client_ip,
        details=f"Exported CSV financial statement for worker {worker.full_name} ({worker.serial_number})."
    )

    from app.models.company import Company
    company = db.query(Company).filter(Company.id == biz_id).first()
    comp_header = (company.name if company else "BANDHSETU").upper()

    output = StringIO()
    writer = csv.writer(output)

    # Header section with Company Name on top
    writer.writerow([comp_header])
    writer.writerow(["ARTISAN FINANCIAL STATEMENT"])
    writer.writerow(["Worker Name", summary.worker_name])
    writer.writerow(["Artisan ID", summary.worker_serial])
    writer.writerow(["Statement Date", date.today().strftime("%d/%m/%Y")])
    writer.writerow([])

    # Financial Summary
    writer.writerow(["Total Earned (Credits)", f"INR {summary.total_earned:.2f}"])
    writer.writerow(["Total Advance Taken", f"INR {summary.total_advance_taken:.2f}"])
    writer.writerow(["Total Payments Made", f"INR {summary.total_payments_made:.2f}"])
    writer.writerow(["Remaining Payable Balance", f"INR {summary.remaining_payable:.2f}"])
    writer.writerow([])

    # Transactions Table
    writer.writerow([
        "Transaction Date",
        "Transaction Code",
        "Description",
        "Type",
        "Debit (INR)",
        "Credit (INR)",
        "Running Balance (INR)",
        "Payment Mode",
        "Reference No",
        "Recorded By",
        "Remarks",
    ])

    for t in summary.transactions:
        writer.writerow([
            t.transaction_date.strftime("%d/%m/%Y"),
            t.transaction_code,
            t.description,
            t.transaction_type,
            f"{t.debit_amount:.2f}" if t.debit_amount > 0 else "0.00",
            f"{t.credit_amount:.2f}" if t.credit_amount > 0 else "0.00",
            f"{t.running_balance:.2f}",
            t.payment_mode or "-",
            t.reference_no or "-",
            t.recorded_by_name,
            f"[REVERSED] {t.remarks or ''}" if t.is_reversed else (t.remarks or ""),
        ])

    csv_data = output.getvalue()
    filename = f"Statement_{summary.worker_serial}_{date.today().strftime('%Y%m%d')}.csv"

    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )
