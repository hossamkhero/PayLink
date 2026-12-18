"""HC6 / US-15 AC2: duplicate TopUpNet callback completes the payment exactly once."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.accounts.models import LedgerEntry
from paylink.fees.models import FeeRule
from paylink.integrations.models import BillerCallbackLog
from paylink.payments.models import Inquiry, Payment


class _AcceptedTopUpResponse:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, str]:
        return {"status": "accepted", "topup_id": "TN-9001"}


def test_duplicate_topupnet_callback_charges_once(
    monkeypatch,
    client: TestClient,
    sara_client: TestClient,
    sara,
    fund,
    make_biller,
    make_biller_service,
    db: Session,
) -> None:
    monkeypatch.setattr(
        "paylink.integrations.topupnet.adapter.httpx.post",
        lambda *args, **kwargs: _AcceptedTopUpResponse(),
    )

    biller = make_biller("TopUpNet")
    svc = make_biller_service(biller, code="MOBILE_TOPUP", required_fields=["phoneNumber"])
    rule = FeeRule(biller_service_id=svc.id, fee_type="FIXED", fixed_amount=Decimal("1.00"))
    db.add(rule)
    db.flush()

    inquiry = Inquiry(
        account_holder_id=sara.id,
        biller_service_id=svc.id,
        fee_rule_id=rule.id,
        input_fields={"phoneNumber": "01000000000"},
        amount_due=Decimal("50.00"),
        service_fee=Decimal("1.00"),
        total=Decimal("51.00"),
        fee_snapshot={"fee_type": "FIXED", "fixed_amount": "1.00"},
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    db.add(inquiry)
    db.flush()

    fund(sara, "200.00")
    fee_before = accounts.balance(db, accounts.system_wallet(db, "FEE_INCOME").id).available

    pay_resp = sara_client.post(
        "/payments",
        json={"inquiry_id": str(inquiry.id)},
        headers={"Idempotency-Key": "hc6-topup-1"},
    )

    assert pay_resp.status_code == 201, pay_resp.text
    assert pay_resp.json()["status"] == "SENT_TO_BILLER"

    reference = pay_resp.json()["reference"]
    payment_id = UUID(pay_resp.json()["id"])
    payload = {
        "reference": reference,
        "status": "success",
        "biller_reference": "TN-9001",
        "eventId": "EV-TN-9001",
    }

    first = client.post("/callbacks/topupnet", json=payload)
    second = client.post("/callbacks/topupnet", json=payload)
    # Even a new eventId for the already-completed payment must be ignored.
    third = client.post("/callbacks/topupnet", json={**payload, "eventId": "EV-TN-9002"})

    assert first.status_code == second.status_code == third.status_code == 200
    assert first.json()["processing_result"] == "APPLIED"
    assert second.json()["processing_result"] == "IGNORED_DUPLICATE"
    assert second.json()["duplicate"] is True
    assert third.json()["processing_result"] == "IGNORED_FINAL"

    payment = db.get(Payment, payment_id)
    assert payment is not None
    assert payment.status == "COMPLETED"

    bal = accounts.balance(db, accounts.wallet_of(db, sara.id).id)
    assert (bal.available, bal.held) == (Decimal("149.00"), Decimal("0.00"))
    assert accounts.balance(db, accounts.system_wallet(db, "FEE_INCOME").id).available == (
        fee_before + Decimal("1.00")
    )

    charges = db.scalars(
        select(LedgerEntry).where(
            LedgerEntry.payment_id == payment_id,
            LedgerEntry.wallet_id == accounts.wallet_of(db, sara.id).id,
            LedgerEntry.entry_type == "CHARGE",
        )
    ).all()
    assert len(charges) == 1

    logs = db.scalars(
        select(BillerCallbackLog)
        .where(BillerCallbackLog.payment_id == payment_id)
        .order_by(BillerCallbackLog.received_at, BillerCallbackLog.id)
    ).all()
    assert sorted(row.processing_result for row in logs) == [
        "APPLIED",
        "IGNORED_DUPLICATE",
        "IGNORED_FINAL",
    ]
