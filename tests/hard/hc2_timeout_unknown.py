"""HC2 / US-14 AC1: ElectroCo timeout moves payment to UNKNOWN and keeps the hold."""

from decimal import Decimal
from uuid import UUID

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.integrations.models import BillerCallLog
from paylink.payments import service as payments
from paylink.payments.models import Payment


def test_electroco_timeout_becomes_unknown_and_keeps_hold(
    monkeypatch,
    sara_client: TestClient,
    sara,
    fund,
    make_inquiry,
    db: Session,
) -> None:
    def slow_request(*args, **kwargs):
        raise httpx.ReadTimeout("ElectroCo did not respond within 10s")

    monkeypatch.setattr("paylink.integrations.electroco.adapter.httpx.request", slow_request)

    fund(sara, "500.00")
    inquiry = make_inquiry(sara)

    response = sara_client.post(
        "/payments",
        json={"inquiry_id": str(inquiry.id)},
        headers={"Idempotency-Key": "hc2-timeout-1"},
    )

    assert response.status_code == 201, response.text

    body = response.json()
    payment = db.get(Payment, UUID(body["id"]))

    assert payment is not None
    assert body["status"] == "UNKNOWN"
    assert payment.next_retry_at is not None

    # Hold remains locked — UNKNOWN is never auto-refunded (BR-17).
    bal = accounts.balance(db, accounts.wallet_of(db, sara.id).id)
    assert (bal.available, bal.held) == (Decimal("147.50"), Decimal("352.50"))

    history = [row.to_state for row in payments.history(db, payment.id)]
    assert history == ["FUNDS_HELD", "SENT_TO_BILLER", "UNKNOWN"]

    log = db.scalar(select(BillerCallLog).where(BillerCallLog.payment_id == payment.id))
    assert log is not None
    assert log.outcome == "TIMED_OUT"
