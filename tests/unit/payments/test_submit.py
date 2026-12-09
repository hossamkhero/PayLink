"""US-10 / US-11: confirming an inquiry creates and holds one payment, however often it is sent.

The inquiry row is the FR-8 -> FR-9 hand-off: it already carries the amount, the fee and the fee
snapshot, so the submission endpoint never trusts a client-supplied total.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.accounts.models import AccountHolder, LedgerEntry
from paylink.payments.models import Inquiry, Payment
from paylink.payments.service import transition
from paylink.payments.states import PaymentEvent

AMOUNT = Decimal("350.00")
FEE = Decimal("2.50")
TOTAL = Decimal("352.50")


def submit(client: TestClient, inquiry: Inquiry, key: str = "one-tap-123"):
    return client.post(
        "/payments",
        json={"inquiry_id": str(inquiry.id)},
        headers={"Idempotency-Key": key},
    )


def entries_for(db: Session, payment_id: UUID) -> list[LedgerEntry]:
    return list(db.scalars(select(LedgerEntry).where(LedgerEntry.payment_id == payment_id)))


def payments_of(db: Session, holder: AccountHolder) -> int:
    """Payments this holder made. Other tests commit their own payments, so never count all rows."""
    return db.scalar(
        select(func.count()).select_from(Payment).where(Payment.account_holder_id == holder.id)
    )


def test_confirming_an_inquiry_holds_the_total(
    sara_client: TestClient,
    sara: AccountHolder,
    make_inquiry,
    fund,
    db: Session,
) -> None:
    fund(sara, "500.00")
    inquiry = make_inquiry(sara)

    response = submit(sara_client, inquiry)

    assert response.status_code == 201, response.text

    body = response.json()

    assert body["status"] == "FUNDS_HELD"
    assert Decimal(body["amount"]) == AMOUNT
    assert Decimal(body["service_fee"]) == FEE
    assert Decimal(body["total"]) == TOTAL
    assert body["inquiry_id"] == str(inquiry.id)

    [entry] = entries_for(db, UUID(body["id"]))

    assert entry.entry_type == "HOLD"
    assert entry.held_delta == TOTAL

    wallet = accounts.wallet_of(db, sara.id).id
    assert accounts.balance(db, wallet).held == TOTAL


def test_the_same_key_charges_once(
    sara_client: TestClient, sara: AccountHolder, make_inquiry, fund, db: Session
) -> None:
    fund(sara, "500.00")
    inquiry = make_inquiry(sara)

    first = submit(sara_client, inquiry)
    second = submit(sara_client, inquiry)

    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert first.json()["status"] == second.json()["status"]

    payment_id = UUID(first.json()["id"])

    assert payments_of(db, sara) == 1
    assert len(entries_for(db, payment_id)) == 1

    wallet = accounts.wallet_of(db, sara.id).id
    assert accounts.balance(db, wallet).available == Decimal("147.50")


def test_a_different_key_cannot_pay_the_same_inquiry_twice(
    sara_client: TestClient, sara: AccountHolder, make_inquiry, fund, db: Session
) -> None:
    """Two tabs, or an app that makes a new key per tap: the bill is still paid once."""
    fund(sara, "1000.00")
    inquiry = make_inquiry(sara)

    first = submit(sara_client, inquiry, key="first")
    second = submit(sara_client, inquiry, key="second")

    assert first.status_code == 201, first.text
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "INQUIRY_ALREADY_PAID"
    assert payments_of(db, sara) == 1
    assert len(entries_for(db, UUID(first.json()["id"]))) == 1

    wallet = accounts.wallet_of(db, sara.id).id
    assert accounts.balance(db, wallet).held == TOTAL


def test_the_database_refuses_a_second_payment_for_one_inquiry(
    sara: AccountHolder, make_inquiry, make_payment, db: Session
) -> None:
    """The service check can race; the unique inquiry_id is what makes the rule hold."""
    inquiry = make_inquiry(sara)
    first = make_payment(sara)
    first.inquiry_id = inquiry.id
    db.flush()

    second = make_payment(sara)

    with pytest.raises(IntegrityError), db.begin_nested():
        second.inquiry_id = inquiry.id
        db.flush()


def test_two_inquiries_for_the_same_bill_are_two_payments(
    sara_client: TestClient, sara: AccountHolder, make_inquiry, fund, db: Session
) -> None:
    """Paying the same bill again on purpose takes a new inquiry, and that is allowed."""
    fund(sara, "1000.00")

    first = submit(sara_client, make_inquiry(sara), key="first")
    second = submit(sara_client, make_inquiry(sara), key="second")

    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]
    assert payments_of(db, sara) == 2


def test_a_submission_without_a_key_is_rejected(
    sara_client: TestClient, make_inquiry, sara
) -> None:
    inquiry = make_inquiry(sara)

    response = sara_client.post("/payments", json={"inquiry_id": str(inquiry.id)})

    assert response.status_code == 422


def test_an_unknown_inquiry_is_not_found(sara_client: TestClient) -> None:
    response = sara_client.post(
        "/payments",
        json={"inquiry_id": "00000000-0000-0000-0000-000000000000"},
        headers={"Idempotency-Key": "one-tap-123"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "INQUIRY_NOT_FOUND"


def test_another_customers_inquiry_is_not_found(
    client: TestClient, login_as, make_customer, make_inquiry, fund
) -> None:
    other = make_customer("01000000007", name="Omar")
    fund(other, "500.00")
    inquiry = make_inquiry(other)

    sara = make_customer("01000000001", name="Sara")
    response = submit(login_as(sara.phone), inquiry)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "INQUIRY_NOT_FOUND"


def test_an_expired_inquiry_is_rejected(
    sara_client: TestClient, sara: AccountHolder, make_inquiry, fund, db: Session
) -> None:
    fund(sara, "500.00")
    inquiry = make_inquiry(sara, expires_in=timedelta(seconds=-1))

    response = submit(sara_client, inquiry)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INQUIRY_EXPIRED"
    assert payments_of(db, sara) == 0


def test_insufficient_funds_leaves_the_key_usable(
    sara_client: TestClient, sara: AccountHolder, make_inquiry, fund, db: Session
) -> None:
    inquiry = make_inquiry(sara)

    refused = submit(sara_client, inquiry)

    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "INSUFFICIENT_FUNDS"
    assert payments_of(db, sara) == 0

    fund(sara, "500.00")
    accepted = submit(sara_client, inquiry)

    assert accepted.status_code == 201
    assert payments_of(db, sara) == 1


def test_a_replay_returns_the_current_status(
    sara_client: TestClient, sara: AccountHolder, make_inquiry, fund, db: Session
) -> None:
    fund(sara, "500.00")
    inquiry = make_inquiry(sara)

    first = submit(sara_client, inquiry)
    payment = db.get(Payment, UUID(first.json()["id"]))
    transition(db, payment, PaymentEvent.SENT_TO_BILLER)

    second = submit(sara_client, inquiry)

    assert second.status_code == 201
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["status"] == "SENT_TO_BILLER"


def test_a_replay_survives_the_inquiry_expiring(
    sara_client: TestClient, sara: AccountHolder, make_inquiry, fund, db: Session
) -> None:
    fund(sara, "500.00")
    inquiry = make_inquiry(sara)

    first = submit(sara_client, inquiry)
    inquiry.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()

    second = submit(sara_client, inquiry)

    assert second.status_code == 201
    assert second.json()["id"] == first.json()["id"]
