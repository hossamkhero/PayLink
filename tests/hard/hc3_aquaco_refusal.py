"""HC3 / US-13 AC2: AquaCo SOAP refusal transitions FAILED -> REFUNDED and releases hold."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.fees.models import FeeRule
from paylink.integrations.models import BillerCallLog
from paylink.payments import service as payments
from paylink.payments.models import Inquiry, Payment


class _SoapFaultResponse:
    content = (
        b"<Envelope><Body><Fault>"
        b"<Code>BILL_REJECTED</Code>"
        b"<Message>AquaCo refused the payment.</Message>"
        b"</Fault></Body></Envelope>"
    )

    def raise_for_status(self) -> None:
        return None


def test_aquaco_refusal_refunds_hold_with_no_fee(
    monkeypatch,
    sara_client: TestClient,
    sara,
    fund,
    make_biller,
    make_biller_service,
    db: Session,
) -> None:
    monkeypatch.setattr(
        "paylink.integrations.aquaco.adapter.httpx.post",
        lambda *args, **kwargs: _SoapFaultResponse(),
    )

    biller = make_biller("AquaCo")
    svc = make_biller_service(biller, code="WATER", required_fields=["accountNumber"])
    rule = FeeRule(biller_service_id=svc.id, fee_type="FIXED", fixed_amount=Decimal("2.50"))
    db.add(rule)
    db.flush()

    inquiry = Inquiry(
        account_holder_id=sara.id,
        biller_service_id=svc.id,
        fee_rule_id=rule.id,
        input_fields={"accountNumber": "AQ-42"},
        amount_due=Decimal("120.00"),
        service_fee=Decimal("2.50"),
        total=Decimal("122.50"),
        fee_snapshot={"fee_type": "FIXED", "fixed_amount": "2.50"},
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    db.add(inquiry)
    db.flush()

    fund(sara, "500.00")
    fee_before = accounts.balance(db, accounts.system_wallet(db, "FEE_INCOME").id).available

    response = sara_client.post(
        "/payments",
        json={"inquiry_id": str(inquiry.id)},
        headers={"Idempotency-Key": "hc3-refuse-1"},
    )

    assert response.status_code == 201, response.text

    body = response.json()
    payment = db.get(Payment, UUID(body["id"]))

    assert payment is not None
    assert body["status"] == "REFUNDED"
    assert body["failure_reason"] == "AquaCo refused the payment."

    # Hold is fully released and no fee is earned (BR-16).
    bal = accounts.balance(db, accounts.wallet_of(db, sara.id).id)
    assert (bal.available, bal.held) == (Decimal("500.00"), Decimal("0.00"))
    assert accounts.balance(db, accounts.system_wallet(db, "FEE_INCOME").id).available == fee_before

    history = [row.to_state for row in payments.history(db, payment.id)]
    assert history == ["FUNDS_HELD", "SENT_TO_BILLER", "FAILED", "REFUNDED"]

    log = db.scalar(select(BillerCallLog).where(BillerCallLog.payment_id == payment.id))
    assert log is not None
    assert log.outcome == "REFUSED"
