import logging
import secrets
from datetime import date, datetime, timedelta
from typing import List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import desc, and_, func, case
from fastapi import HTTPException, status

from app.database.session import atomic_transaction
from app.models.worker import Worker
from app.models.payment_record import PaymentRecord
from app.models.money_transaction import MoneyTransaction
from app.models.audit_log import AuditLog
from app.utils.formatters import format_ist_datetime
from app.schemas.payment import (
    AdvanceCreateRequest,
    PayoutCreateRequest,
    MoneyTransactionResponse,
    MoneyLedgerSummary,
    FinancialReversalRequest,
    FinancialCorrectionRequest,
)

logger = logging.getLogger("bandhsetu.services.payment")


class PaymentService:

    @staticmethod
    def generate_money_txn_code(db: Session) -> str:
        """
        Generates a unique Financial Transaction ID: FIN-YYYYMMDD-XXXX
        """
        today_str = date.today().strftime("%Y%m%d")
        prefix = f"FIN-{today_str}-"
        max_id = db.query(func.max(MoneyTransaction.id)).scalar() or 0
        candidate = f"{prefix}{max_id + 1:04d}"
        if db.query(MoneyTransaction.id).filter(MoneyTransaction.transaction_code == candidate).first():
            candidate = f"{prefix}{max_id + 1:04d}-{secrets.token_hex(2).upper()}"
        return candidate

    @staticmethod
    def check_duplicate_payment(
        db: Session,
        worker_id: int,
        amount: float,
        payment_mode: str,
        reference_no: Optional[str] = None,
        business_id: Optional[int] = None,
    ) -> None:
        """
        Guards against duplicate payments within the company:
        1. Checks uniqueness of non-empty reference number (e.g. UPI UTR / Bank Ref).
        2. Guards against rapid accidental double-submissions (same worker, amount, mode within 30s).
        """
        if reference_no and reference_no.strip():
            ref = reference_no.strip()
            ref_q = db.query(PaymentRecord).filter(PaymentRecord.reference_no == ref)
            if business_id is not None:
                ref_q = ref_q.filter(PaymentRecord.business_id == business_id)
            if ref_q.first():
                raise HTTPException(
                    status_code=400,
                    detail=f"Payment reference number '{ref}' has already been recorded in the system. Duplicate rejected."
                )

        # 30-second rapid repeat check
        recent_threshold = datetime.utcnow() - timedelta(seconds=30)
        dup_q = db.query(PaymentRecord).filter(
            PaymentRecord.worker_id == worker_id,
            PaymentRecord.amount == amount,
            PaymentRecord.payment_mode == payment_mode,
            PaymentRecord.created_at >= recent_threshold
        )
        if business_id is not None:
            dup_q = dup_q.filter(PaymentRecord.business_id == business_id)
        if dup_q.first():
            raise HTTPException(
                status_code=400,
                detail=f"Duplicate payment detected. A payment of ₹{amount:.2f} for this worker was already recorded moments ago."
            )

    @staticmethod
    def record_advance(
        db: Session,
        data: AdvanceCreateRequest,
        user_id: Optional[int] = None,
        user_name: Optional[str] = "Admin",
        business_id: Optional[int] = None,
    ) -> MoneyTransaction:
        """
        Records cash or digital advance taken by worker.
        Worker-Account Perspective: DEBITS the worker's money account and reduces payable balance.
        """
        worker_query = db.query(Worker).filter(Worker.id == data.worker_id)
        if business_id is not None:
            worker_query = worker_query.filter(Worker.business_id == business_id)
        worker = worker_query.with_for_update().first()
        if not worker:
            raise HTTPException(status_code=404, detail=f"Worker #{data.worker_id} not found.")

        if data.amount <= 0:
            raise HTTPException(status_code=400, detail="Advance amount must be greater than zero.")

        # Duplicate check
        PaymentService.check_duplicate_payment(
            db=db,
            worker_id=worker.id,
            amount=data.amount,
            payment_mode=data.payment_mode,
            reference_no=data.reference_no,
            business_id=worker.business_id or business_id or 1,
        )

        pay_dt = data.payment_date or date.today()
        ref = data.reference_no.strip() if data.reference_no else None
        biz_id = worker.business_id or business_id or 1

        try:
            with atomic_transaction(db):
                # 1. Create PaymentRecord
                payment = PaymentRecord(
                    business_id=biz_id,
                    worker_id=worker.id,
                    payment_type="Advance Given",
                    amount=data.amount,
                    payment_mode=data.payment_mode,
                    reference_no=ref,
                    disbursed_by_id=user_id,
                    disbursed_by_name=user_name,
                    payment_date=pay_dt,
                    notes=data.remarks,
                )
                db.add(payment)
                db.flush()

                # 2. Atomic Update Worker Payable Balance on DB engine level (Advance reduces balance)
                db.query(Worker).filter(Worker.id == worker.id).update(
                    {
                        Worker.payable_balance: Worker.payable_balance - data.amount,
                        Worker.version: Worker.version + 1,
                    },
                    synchronize_session="fetch"
                )
                db.refresh(worker)

                # 3. Create MoneyTransaction (DEBIT: Worker takes cash/money)
                txn_code = PaymentService.generate_money_txn_code(db)
                desc_text = f"Advance Taken via {data.payment_mode}"
                if ref:
                    desc_text += f" (Ref: {ref})"

                money_txn = MoneyTransaction(
                    business_id=biz_id,
                    transaction_code=txn_code,
                    worker_id=worker.id,
                    payment_record_id=payment.id,
                    transaction_date=pay_dt,
                    transaction_type="ADVANCE_GIVEN",
                    description=desc_text,
                    credit_amount=0.00,
                    debit_amount=data.amount,
                    running_balance=worker.payable_balance,
                    payment_mode=data.payment_mode,
                    reference_no=ref,
                    recorded_by_id=user_id,
                    recorded_by_name=user_name,
                    remarks=data.remarks,
                )
                db.add(money_txn)

                # 4. Audit Log
                audit = AuditLog(
                    business_id=biz_id,
                    user_id=user_id,
                    user_email=user_name,
                    action="ADVANCE_GIVEN_RECORDED",
                    ip_address="127.0.0.1",
                    details=f"Recorded advance of ₹{data.amount:.2f} via {data.payment_mode} to {worker.full_name} ({worker.serial_number}). New balance: ₹{worker.payable_balance:.2f}",
                    timestamp_ist=format_ist_datetime(),
                )
                db.add(audit)

            db.refresh(money_txn)
            return money_txn
        except Exception as e:
            logger.error(f"Error in atomic record_advance: {e}")
            raise

    @staticmethod
    def record_payout(
        db: Session,
        data: PayoutCreateRequest,
        user_id: Optional[int] = None,
        user_name: Optional[str] = "Admin",
        business_id: Optional[int] = None,
    ) -> MoneyTransaction:
        """
        Records wage payout (partial payment or full settlement).
        Worker-Account Perspective: DEBITS the worker's money account and reduces payable balance.
        """
        worker_query = db.query(Worker).filter(Worker.id == data.worker_id)
        if business_id is not None:
            worker_query = worker_query.filter(Worker.business_id == business_id)
        worker = worker_query.with_for_update().first()
        if not worker:
            raise HTTPException(status_code=404, detail=f"Worker #{data.worker_id} not found.")

        payout_amount = data.amount
        if data.is_full_settlement and payout_amount == 0:
            payout_amount = max(0.0, float(worker.payable_balance))

        if payout_amount <= 0:
            raise HTTPException(status_code=400, detail="Payout amount must be greater than zero.")

        # Duplicate check
        PaymentService.check_duplicate_payment(
            db=db,
            worker_id=worker.id,
            amount=payout_amount,
            payment_mode=data.payment_mode,
            reference_no=data.reference_no,
            business_id=worker.business_id or business_id or 1,
        )

        pay_dt = data.payment_date or date.today()
        ref = data.reference_no.strip() if data.reference_no else None
        biz_id = worker.business_id or business_id or 1

        try:
            with atomic_transaction(db):
                # 1. Create PaymentRecord
                payment = PaymentRecord(
                    business_id=biz_id,
                    worker_id=worker.id,
                    payment_type="Wage Payout",
                    amount=payout_amount,
                    payment_mode=data.payment_mode,
                    reference_no=ref,
                    disbursed_by_id=user_id,
                    disbursed_by_name=user_name,
                    payment_date=pay_dt,
                    notes=data.remarks,
                )
                db.add(payment)
                db.flush()

                # 2. Atomic Update Worker Payable Balance on DB engine level
                db.query(Worker).filter(Worker.id == worker.id).update(
                    {
                        Worker.payable_balance: Worker.payable_balance - payout_amount,
                        Worker.version: Worker.version + 1,
                    },
                    synchronize_session="fetch"
                )
                db.refresh(worker)

                # 3. Create MoneyTransaction (DEBIT: Money paid to worker)
                txn_code = PaymentService.generate_money_txn_code(db)
                desc_text = f"Wage Payout via {data.payment_mode}"
                if data.is_full_settlement:
                    desc_text += " (Full Settlement)"
                if ref:
                    desc_text += f" (Ref: {ref})"

                money_txn = MoneyTransaction(
                    business_id=biz_id,
                    transaction_code=txn_code,
                    worker_id=worker.id,
                    payment_record_id=payment.id,
                    transaction_date=pay_dt,
                    transaction_type="WAGE_PAYOUT",
                    description=desc_text,
                    credit_amount=0.00,
                    debit_amount=payout_amount,
                    running_balance=worker.payable_balance,
                    payment_mode=data.payment_mode,
                    reference_no=ref,
                    recorded_by_id=user_id,
                    recorded_by_name=user_name,
                    remarks=data.remarks,
                )
                db.add(money_txn)

                # 4. Audit Log
                audit = AuditLog(
                    business_id=biz_id,
                    user_id=user_id,
                    user_email=user_name,
                    action="WAGE_PAYOUT_RECORDED",
                    ip_address="127.0.0.1",
                    details=f"Disbursed wage payout of ₹{payout_amount:.2f} via {data.payment_mode} to {worker.full_name} ({worker.serial_number}). New balance: ₹{worker.payable_balance:.2f}",
                    timestamp_ist=format_ist_datetime(),
                )
                db.add(audit)

            db.refresh(money_txn)
            return money_txn
        except Exception as e:
            logger.error(f"Error in atomic record_payout: {e}")
            raise

    @staticmethod
    def get_money_ledger_summary(
        db: Session,
        worker_id: int,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        business_id: Optional[int] = None,
    ) -> MoneyLedgerSummary:
        """
        Calculates and returns the complete Money Debit-Credit Ledger for a worker:
        CREDIT = Work earnings & approved adjustments
        DEBIT = Advances taken & wage payments made
        Total Payable = Total Credits - Total Debits.
        """
        worker_q = db.query(Worker).filter(Worker.id == worker_id)
        if business_id is not None:
            worker_q = worker_q.filter(Worker.business_id == business_id)
        worker = worker_q.first()
        if not worker:
            raise HTTPException(status_code=404, detail="Worker not found.")

        # Query all transactions scoped to the worker's company
        all_txns = db.query(MoneyTransaction).filter(
            MoneyTransaction.worker_id == worker.id,
            MoneyTransaction.business_id == worker.business_id,
            MoneyTransaction.is_reversed == False
        ).order_by(MoneyTransaction.transaction_date.asc(), MoneyTransaction.id.asc()).all()

        total_earned = 0.0
        total_advance_taken = 0.0
        total_payments_made = 0.0

        for t in all_txns:
            if t.transaction_type in ("WORK_EARNING", "BONUS_CREDIT"):
                total_earned += float(t.credit_amount)
            elif t.transaction_type == "ADVANCE_GIVEN":
                total_advance_taken += float(t.debit_amount)
            elif t.transaction_type == "WAGE_PAYOUT":
                total_payments_made += float(t.debit_amount)
            elif t.transaction_type == "CORRECTION_REVERSAL":
                # Adjustment entries already compensated
                pass

        total_earned = round(total_earned, 2)
        total_advance_taken = round(total_advance_taken, 2)
        total_payments_made = round(total_payments_made, 2)
        remaining_payable = round(total_earned - total_advance_taken - total_payments_made, 2)

        # Apply optional date filter to the returned transaction list
        query = db.query(MoneyTransaction).filter(MoneyTransaction.worker_id == worker.id)
        if start_date:
            query = query.filter(MoneyTransaction.transaction_date >= start_date)
        if end_date:
            query = query.filter(MoneyTransaction.transaction_date <= end_date)

        filtered_txns = query.order_by(
            desc(MoneyTransaction.transaction_date), desc(MoneyTransaction.id)
        ).all()

        txn_responses = [
            MoneyTransactionResponse.model_validate(t) for t in filtered_txns
        ]

        return MoneyLedgerSummary(
            worker_id=worker.id,
            worker_name=worker.full_name,
            worker_serial=worker.serial_number,
            total_earned=total_earned,
            total_advance_taken=total_advance_taken,
            total_payments_made=total_payments_made,
            remaining_payable=remaining_payable,
            transactions=txn_responses,
        )

    @staticmethod
    def reverse_money_transaction(
        db: Session,
        txn_id: int,
        req: FinancialReversalRequest,
        user_id: Optional[int] = None,
        user_name: Optional[str] = "Admin",
        business_id: Optional[int] = None,
    ) -> MoneyTransaction:
        """
        Auditable Reversal of an erroneous financial transaction.
        Never permanently deletes any record; marks is_reversed=True, records who reversed it,
        atomically updates worker balance, and posts a compensating CORRECTION_REVERSAL entry.
        """
        txn_q = db.query(MoneyTransaction).filter(MoneyTransaction.id == txn_id)
        if business_id is not None:
            txn_q = txn_q.filter(MoneyTransaction.business_id == business_id)
        txn = txn_q.with_for_update().first()
        if not txn:
            raise HTTPException(status_code=404, detail="Financial transaction not found.")
        if txn.is_reversed:
            raise HTTPException(status_code=400, detail="Transaction is already reversed.")
        if txn.transaction_type == "CORRECTION_REVERSAL":
            raise HTTPException(status_code=400, detail="A reversal entry cannot itself be reversed.")

        worker = db.query(Worker).filter(
            Worker.id == txn.worker_id,
            Worker.business_id == txn.business_id
        ).with_for_update().first()
        if not worker:
            raise HTTPException(status_code=404, detail="Worker associated with transaction not found.")

        biz_id = txn.business_id or business_id or 1

        try:
            with atomic_transaction(db):
                # Mark original as reversed with full actor & timestamp audit
                txn.is_reversed = True
                txn.reversal_reason = req.reason
                txn.reversed_by_id = user_id
                txn.reversed_by_name = user_name
                txn.reversed_at = datetime.utcnow()
                reversal_code = PaymentService.generate_money_txn_code(db)
                txn.reversal_ref_code = reversal_code

                # If reversing a DEBIT (Payout or Advance):
                # Money was deducted from worker; reversal restores her payable balance!
                if float(txn.debit_amount) > 0:
                    debit_val = float(txn.debit_amount)
                    db.query(Worker).filter(Worker.id == worker.id).update(
                        {
                            Worker.payable_balance: Worker.payable_balance + debit_val,
                            Worker.version: Worker.version + 1,
                        },
                        synchronize_session="fetch"
                    )
                    db.refresh(worker)
                    comp_txn = MoneyTransaction(
                        business_id=biz_id,
                        transaction_code=reversal_code,
                        worker_id=worker.id,
                        transaction_date=date.today(),
                        transaction_type="CORRECTION_REVERSAL",
                        description=f"[REVERSAL] Restored {txn.description}: {req.reason}",
                        credit_amount=debit_val,
                        debit_amount=0.00,
                        running_balance=worker.payable_balance,
                        payment_mode=txn.payment_mode,
                        recorded_by_id=user_id,
                        recorded_by_name=user_name,
                        remarks=f"Reversal of {txn.transaction_code}: {req.reason}",
                    )
                    db.add(comp_txn)

                # If reversing a CREDIT (Work Earning):
                # Work earning was credited; reversal removes it from payable balance and total earned
                elif float(txn.credit_amount) > 0:
                    credit_val = float(txn.credit_amount)
                    db.query(Worker).filter(Worker.id == worker.id).update(
                        {
                            Worker.payable_balance: Worker.payable_balance - credit_val,
                            Worker.total_earned: case(
                                (Worker.total_earned - credit_val > 0.0, Worker.total_earned - credit_val),
                                else_=0.0,
                            ),
                            Worker.version: Worker.version + 1,
                        },
                        synchronize_session="fetch"
                    )
                    db.refresh(worker)
                    comp_txn = MoneyTransaction(
                        business_id=biz_id,
                        transaction_code=reversal_code,
                        worker_id=worker.id,
                        transaction_date=date.today(),
                        transaction_type="CORRECTION_REVERSAL",
                        description=f"[REVERSAL] Deducted {txn.description}: {req.reason}",
                        credit_amount=0.00,
                        debit_amount=credit_val,
                        running_balance=worker.payable_balance,
                        recorded_by_id=user_id,
                        recorded_by_name=user_name,
                        remarks=f"Reversal of {txn.transaction_code}: {req.reason}",
                    )
                    db.add(comp_txn)

                audit = AuditLog(
                    business_id=biz_id,
                    user_id=user_id,
                    user_email=user_name,
                    action="FINANCIAL_TRANSACTION_REVERSED",
                    ip_address="127.0.0.1",
                    details=f"Reversed transaction {txn.transaction_code} for worker {worker.full_name} by {user_name}. Reason: {req.reason}",
                    timestamp_ist=format_ist_datetime(),
                )
                db.add(audit)

            db.refresh(txn)
            return txn
        except Exception as e:
            logger.error(f"Error in atomic reverse_transaction: {e}")
            raise

    @staticmethod
    def correct_money_transaction(
        db: Session,
        txn_id: int,
        req: FinancialCorrectionRequest,
        user_id: Optional[int] = None,
        user_name: Optional[str] = "Admin",
        business_id: Optional[int] = None,
    ) -> MoneyTransaction:
        """
        Atomically reverses an erroneous debit transaction (ADVANCE_GIVEN or WAGE_PAYOUT)
        and posts a new corrected transaction with full audit linkage (never overwrites old records).
        """
        txn_q = db.query(MoneyTransaction).filter(MoneyTransaction.id == txn_id)
        if business_id is not None:
            txn_q = txn_q.filter(MoneyTransaction.business_id == business_id)
        orig_txn = txn_q.with_for_update().first()
        if not orig_txn:
            raise HTTPException(status_code=404, detail="Financial transaction not found.")
        if orig_txn.is_reversed:
            raise HTTPException(status_code=400, detail="Transaction is already reversed.")
        if orig_txn.transaction_type not in ("ADVANCE_GIVEN", "WAGE_PAYOUT"):
            raise HTTPException(
                status_code=400,
                detail="Only ADVANCE_GIVEN or WAGE_PAYOUT entries can be corrected via replacement entry."
            )

        worker = db.query(Worker).filter(
            Worker.id == orig_txn.worker_id,
            Worker.business_id == orig_txn.business_id
        ).with_for_update().first()
        if not worker:
            raise HTTPException(status_code=404, detail="Worker associated with transaction not found.")

        biz_id = orig_txn.business_id or business_id or 1
        new_mode = req.payment_mode or orig_txn.payment_mode or "Cash"
        new_ref = req.reference_no.strip() if req.reference_no else None
        old_amount = float(orig_txn.debit_amount)
        new_amount = float(req.corrected_amount)
        net_delta = old_amount - new_amount  # + if old was higher, - if new is higher

        try:
            with atomic_transaction(db):
                # 1. Mark original as reversed
                orig_txn.is_reversed = True
                orig_txn.reversal_reason = f"Corrected: {req.reason}"
                orig_txn.reversed_by_id = user_id
                orig_txn.reversed_by_name = user_name
                orig_txn.reversed_at = datetime.utcnow()
                reversal_code = PaymentService.generate_money_txn_code(db)
                orig_txn.reversal_ref_code = reversal_code

                # 2. Update worker balance atomically by net difference
                db.query(Worker).filter(Worker.id == worker.id).update(
                    {
                        Worker.payable_balance: Worker.payable_balance + net_delta,
                        Worker.version: Worker.version + 1,
                    },
                    synchronize_session="fetch"
                )
                db.refresh(worker)

                # 3. Post compensating reversal entry
                rev_txn = MoneyTransaction(
                    business_id=biz_id,
                    transaction_code=reversal_code,
                    worker_id=worker.id,
                    transaction_date=date.today(),
                    transaction_type="CORRECTION_REVERSAL",
                    description=f"[REVERSAL] Correction of {orig_txn.transaction_code}: {req.reason}",
                    credit_amount=old_amount,
                    debit_amount=0.00,
                    running_balance=round(float(worker.payable_balance) + new_amount, 2),
                    payment_mode=orig_txn.payment_mode,
                    recorded_by_id=user_id,
                    recorded_by_name=user_name,
                    remarks=f"Reversal for correction of {orig_txn.transaction_code}",
                )
                db.add(rev_txn)
                db.flush()

                # 4. Create new corrected PaymentRecord & MoneyTransaction
                pay_type = "Advance Given" if orig_txn.transaction_type == "ADVANCE_GIVEN" else "Wage Payout"
                new_payment = PaymentRecord(
                    business_id=biz_id,
                    worker_id=worker.id,
                    payment_type=pay_type,
                    amount=new_amount,
                    payment_mode=new_mode,
                    reference_no=new_ref,
                    disbursed_by_id=user_id,
                    disbursed_by_name=user_name,
                    payment_date=date.today(),
                    notes=req.remarks or f"Corrected from {orig_txn.transaction_code}: {req.reason}",
                )
                db.add(new_payment)
                db.flush()

                corrected_code = PaymentService.generate_money_txn_code(db)
                corrected_txn = MoneyTransaction(
                    business_id=biz_id,
                    transaction_code=corrected_code,
                    worker_id=worker.id,
                    payment_record_id=new_payment.id,
                    transaction_date=date.today(),
                    transaction_type=orig_txn.transaction_type,
                    description=f"[CORRECTED] {pay_type} via {new_mode} (replaces {orig_txn.transaction_code})",
                    credit_amount=0.00,
                    debit_amount=new_amount,
                    running_balance=worker.payable_balance,
                    payment_mode=new_mode,
                    reference_no=new_ref,
                    recorded_by_id=user_id,
                    recorded_by_name=user_name,
                    remarks=req.remarks or req.reason,
                    corrected_from_code=orig_txn.transaction_code,
                )
                db.add(corrected_txn)

                audit = AuditLog(
                    business_id=biz_id,
                    user_id=user_id,
                    user_email=user_name,
                    action="FINANCIAL_TRANSACTION_CORRECTED",
                    ip_address="127.0.0.1",
                    details=(
                        f"Corrected {orig_txn.transaction_code} (₹{old_amount:.2f}) -> {corrected_code} (₹{new_amount:.2f}) "
                        f"for {worker.full_name} by {user_name}. Reason: {req.reason}"
                    ),
                    timestamp_ist=format_ist_datetime(),
                )
                db.add(audit)

            db.refresh(corrected_txn)
            return corrected_txn
        except Exception as e:
            logger.error(f"Error in atomic correct_money_transaction: {e}")
            raise
