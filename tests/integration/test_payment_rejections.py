"""US-19 / FR-18: a payment that breaks a limit is a REJECTED payment, not a broken request.

The payment row is the audit trail of the attempt. It is created, checked and refused in one
transaction, and it never gets a ledger entry. The idempotency key is claimed by the first attempt,
so a retry needs a new key — and a rejected attempt does not stop the same inquiry being paid later.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.accounts.models import AccountBlock, AccountHolder, LedgerEntry
from paylink.integrations import registry
from paylink.integrations.base import BillerAccepted, BillerAdapter, PayRequest
from paylink.payments.models import Inquiry, Payment

KEY = "one-tap-123"


class _AcceptingElectroCo(BillerAdapter):
    def inquire(self, input_fields):
        raise NotImplementedError

    def pay(self, request: PayRequest):
        return BillerAccepted(biller_reference=f"EC-{request.reference}")

    def check_status(self, reference: str):
        raise NotImplementedError


@pytest.fixture(autouse=True)
def _stub_electroco():
    registry.load_adapters()
    previous = registry.ADAPTERS.get("electroco")
    registry.ADAPTERS["electroco"] = _AcceptingElectroCo

    yield

    if previous is None:
        registry.ADAPTERS.pop("electroco", None)
    else:
        registry.ADAPTERS["electroco"] = previous


def submit(client: TestClient, inquiry: Inquiry, key: str = KEY):
    return client.post(
        "/payments",
        json={"inquiry_id": str(inquiry.id)},
        headers={"Idempotency-Key": key},
    )


def payments_of(db: Session, holder: AccountHolder) -> int:
    """Payments this holder made. Other tests commit their own, so scope the count."""
    return db.scalar(
        select(func.count()).select_from(Payment).where(Payment.account_holder_id == holder.id)
    )


def ledger_for(db: Session, payment_id: UUID) -> list[LedgerEntry]:
    return list(db.scalars(select(LedgerEntry).where(LedgerEntry.payment_id == payment_id)))


def test_a_single_payment_over_the_limit_is_rejected(
    make_customer, login_as, fund, make_inquiry, db: Session
) -> None:
    verified = make_customer("01000000003", name="Verified", level="VERIFIED")
    client = login_as(verified.phone)
    fund(verified, "20000.00")
    inquiry = make_inquiry(verified, amount=Decimal("10001.00"))

    response = submit(client, inquiry)

    assert response.status_code == 201, response.text

    body = response.json()

    assert body["status"] == "REJECTED"
    assert body["rejection_reason"] == "EXCEEDS_SINGLE_LIMIT"
    assert ledger_for(db, UUID(body["id"])) == []
    assert payments_of(db, verified) == 1


def test_a_payment_over_the_daily_limit_is_rejected(
    sara_client: TestClient,
    sara: AccountHolder,
    make_payment,
    make_inquiry,
    fund,
    db: Session,
) -> None:
    make_payment(sara, status="COMPLETED", amount=Decimal("4900.00"), fee=Decimal("0.00"))
    fund(sara, "500.00")
    inquiry = make_inquiry(sara, amount=Decimal("200.00"))

    response = submit(sara_client, inquiry)

    assert response.status_code == 201, response.text

    body = response.json()

    assert body["status"] == "REJECTED"
    assert body["rejection_reason"] == "EXCEEDS_DAILY_LIMIT"
    assert ledger_for(db, UUID(body["id"])) == []


def test_insufficient_funds_is_a_rejected_payment(
    sara_client: TestClient, sara: AccountHolder, make_inquiry, db: Session
) -> None:
    inquiry = make_inquiry(sara)

    response = submit(sara_client, inquiry)

    assert response.status_code == 201, response.text

    body = response.json()

    assert body["status"] == "REJECTED"
    assert body["rejection_reason"] == "INSUFFICIENT_FUNDS"
    assert ledger_for(db, UUID(body["id"])) == []
    assert payments_of(db, sara) == 1

    wallet = accounts.wallet_of(db, sara.id)

    assert accounts.balance(db, wallet.id).available == Decimal("0.00")


def test_a_rejected_payment_keeps_its_key(
    sara_client: TestClient, sara: AccountHolder, make_inquiry, db: Session
) -> None:
    inquiry = make_inquiry(sara)

    first = submit(sara_client, inquiry)
    second = submit(sara_client, inquiry)

    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert second.json()["status"] == "REJECTED"
    assert payments_of(db, sara) == 1


def test_a_new_key_after_a_top_up_pays(
    sara_client: TestClient, sara: AccountHolder, make_inquiry, fund, db: Session
) -> None:
    inquiry = make_inquiry(sara)

    rejected = submit(sara_client, inquiry)

    assert rejected.json()["status"] == "REJECTED"

    fund(sara, "500.00")
    accepted = submit(sara_client, inquiry, key="after-top-up")

    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["status"] == "COMPLETED"
    assert accepted.json()["id"] != rejected.json()["id"]
    assert payments_of(db, sara) == 2
    assert ledger_for(db, UUID(rejected.json()["id"])) == []

    wallet = accounts.wallet_of(db, sara.id).id
    entries = [e for e in ledger_for(db, UUID(accepted.json()["id"])) if e.wallet_id == wallet]

    assert [e.entry_type for e in entries] == ["HOLD", "CHARGE"]


def test_a_velocity_block_rejects_the_sixth_payment(
    sara_client: TestClient,
    sara: AccountHolder,
    make_payment,
    make_inquiry,
    fund,
    db: Session,
) -> None:
    for _ in range(5):
        make_payment(sara, status="COMPLETED")

    fund(sara, "500.00")
    inquiry = make_inquiry(sara)

    response = submit(sara_client, inquiry)

    assert response.status_code == 201, response.text

    body = response.json()

    assert body["status"] == "REJECTED"
    assert body["rejection_reason"] == "VELOCITY_BLOCKED"
    assert ledger_for(db, UUID(body["id"])) == []

    block = db.scalars(select(AccountBlock).where(AccountBlock.account_holder_id == sara.id)).one()

    assert block.reason_code == "VELOCITY"
    assert block.blocked_until > datetime.now(UTC)


def test_a_blocked_account_is_rejected(
    sara_client: TestClient,
    sara: AccountHolder,
    make_inquiry,
    fund,
    db: Session,
) -> None:
    now = datetime.now(UTC)

    db.add(
        AccountBlock(
            account_holder_id=sara.id,
            reason_code="MANUAL",
            blocked_from=now,
            blocked_until=now + timedelta(minutes=10),
        )
    )
    db.flush()

    fund(sara, "500.00")

    response = submit(sara_client, make_inquiry(sara))

    assert response.status_code == 201, response.text

    body = response.json()

    assert body["status"] == "REJECTED"
    assert body["rejection_reason"] == "ACCOUNT_BLOCKED"
    assert ledger_for(db, UUID(body["id"])) == []


def test_an_expired_block_no_longer_rejects(
    sara_client: TestClient,
    sara: AccountHolder,
    make_inquiry,
    fund,
    db: Session,
) -> None:
    now = datetime.now(UTC)

    db.add(
        AccountBlock(
            account_holder_id=sara.id,
            reason_code="MANUAL",
            blocked_from=now - timedelta(minutes=11),
            blocked_until=now - timedelta(minutes=1),
        )
    )
    db.flush()

    fund(sara, "500.00")

    response = submit(sara_client, make_inquiry(sara))

    assert response.status_code == 201, response.text
    assert response.json()["status"] == "COMPLETED"


def test_the_daily_limit_ignores_rejected_payments(
    sara_client: TestClient,
    sara: AccountHolder,
    make_payment,
    make_inquiry,
    fund,
    db: Session,
) -> None:
    make_payment(sara, status="REJECTED", amount=Decimal("4900.00"), fee=Decimal("0.00"))
    fund(sara, "500.00")

    response = submit(sara_client, make_inquiry(sara, amount=Decimal("200.00")))

    assert response.status_code == 201, response.text
    assert response.json()["status"] == "COMPLETED"


def test_the_daily_limit_counts_failed_payments(
    sara_client: TestClient,
    sara: AccountHolder,
    make_payment,
    make_inquiry,
    fund,
    db: Session,
) -> None:
    make_payment(sara, status="FAILED", amount=Decimal("4900.00"), fee=Decimal("0.00"))
    fund(sara, "500.00")

    response = submit(sara_client, make_inquiry(sara, amount=Decimal("200.00")))

    assert response.status_code == 201, response.text
    assert response.json()["status"] == "REJECTED"
    assert response.json()["rejection_reason"] == "EXCEEDS_DAILY_LIMIT"


def test_a_payment_below_the_minimum_is_rejected(
    sara_client: TestClient, sara: AccountHolder, make_inquiry, fund, db: Session
) -> None:
    fund(sara, "500.00")

    response = submit(sara_client, make_inquiry(sara, amount=Decimal("1.00"), fee=Decimal("0.00")))

    assert response.status_code == 201, response.text

    body = response.json()

    assert body["status"] == "REJECTED"
    assert body["rejection_reason"] == "BELOW_MINIMUM_AMOUNT"
