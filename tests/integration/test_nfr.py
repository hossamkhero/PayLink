"""Automated checks for NFR-3 (resilience / fault isolation) and NFR-5 (100% auditability)."""

from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tests.conftest import build_payment

from paylink.accounts import service as accounts
from paylink.accounts.models import LedgerEntry
from paylink.catalog.models import Biller
from paylink.integrations.base import BillerAccepted, BillerError, BillerTimedOut, PayRequest
from paylink.payments import service as payments
from paylink.payments.states import PaymentEvent
from paylink.shared.audit import SYSTEM
from paylink.shared.models import AuditLog


def _held_payment(db: Session, holder: Any, amount: Decimal, adapter_key: str) -> Any:
    payment = build_payment(db, holder, status="INITIATED", amount=amount)
    biller = db.get(Biller, payment.biller_service_id)
    if biller is None:
        from paylink.catalog.models import BillerService

        svc = db.get(BillerService, payment.biller_service_id)
        assert svc is not None
        biller = db.get(Biller, svc.biller_id)
        assert biller is not None

    biller.adapter_key = adapter_key
    accounts.hold(
        db,
        payment.wallet_id,
        payment.total,
        actor=SYSTEM,
        payment_id=payment.id,
        correlation_id=payment.correlation_id,
    )
    payments.transition(db, payment, PaymentEvent.FUNDS_HELD)
    db.flush()

    return payment


def test_nfr3_biller_outage_does_not_block_other_billers(db: Session, make_customer, fund) -> None:
    """When one biller returns 500/timeouts, payments to a healthy biller succeed at 100%."""
    sara = make_customer(phone="01099990001", name="Sara", level="VERIFIED")
    omar = make_customer(phone="01099990002", name="Omar", level="VERIFIED")
    fund(sara, "5000.00")
    fund(omar, "5000.00")

    failing_payment = _held_payment(db, sara, Decimal("100.00"), "electroco")
    healthy_payment = _held_payment(db, omar, Decimal("100.00"), "aquaco")

    def deliver(_db: Session, biller: Biller, _req: PayRequest, **_kw: Any) -> Any:
        if biller.adapter_key == "electroco":
            return BillerError(raw_code="HTTP_500", message="ElectroCo outage")

        return BillerAccepted(biller_reference="AQ-HEALTHY-1")

    res_fail = payments.send(db, failing_payment, deliver=deliver)
    res_ok = payments.send(db, healthy_payment, deliver=deliver)

    # Outage parks the failing biller's payment in UNKNOWN without touching the healthy biller.
    assert res_fail.status == "UNKNOWN"
    assert res_ok.status == "COMPLETED"

    # Also verify a timeout on ElectroCo does not break AquaCo.
    timeout_payment = _held_payment(db, sara, Decimal("50.00"), "electroco")
    healthy_payment_2 = _held_payment(db, omar, Decimal("50.00"), "aquaco")

    def deliver_timeout(_db: Session, biller: Biller, _req: PayRequest, **_kw: Any) -> Any:
        if biller.adapter_key == "electroco":
            return BillerTimedOut(raw_code="TIMEOUT")

        return BillerAccepted(biller_reference="AQ-HEALTHY-2")

    assert payments.send(db, timeout_payment, deliver=deliver_timeout).status == "UNKNOWN"
    assert payments.send(db, healthy_payment_2, deliver=deliver_timeout).status == "COMPLETED"


def test_nfr5_every_ledger_entry_has_a_money_audit_row(
    db: Session, sara, fund, make_inquiry
) -> None:
    """100% of money movements (top-up, hold, capture, release) have a matching MONEY audit row."""
    fund(sara, "1000.00")

    inq_ok = make_inquiry(sara, amount=Decimal("100.00"), fee=Decimal("2.50"))
    pay_ok = payments.pay(db, inq_ok, "nfr5-ok", actor=payments.SYSTEM)
    payments.transition(db, pay_ok, PaymentEvent.SENT_TO_BILLER)
    payments.complete(db, pay_ok)

    inq_fail = make_inquiry(sara, amount=Decimal("80.00"), fee=Decimal("2.50"))
    pay_fail = payments.pay(db, inq_fail, "nfr5-fail", actor=payments.SYSTEM)
    payments.transition(db, pay_fail, PaymentEvent.SENT_TO_BILLER)
    payments.refund(db, pay_fail, reason="Refused")
    db.flush()

    ledger_count = db.scalar(select(func.count()).select_from(LedgerEntry))
    audit_count = db.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.audit_type == "MONEY")
    )

    assert ledger_count is not None and ledger_count > 0
    assert ledger_count == audit_count
