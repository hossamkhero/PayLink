"""FR-18 at the service level: the order of the fraud chain and the edges of its windows.

The HTTP tests prove the customer-facing contract. These prove the parts that are easy to get
wrong and hard to see: which rule wins, which day a payment belongs to, and which payments the
velocity window counts (A-3, A-5).
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.accounts.models import AccountBlock, AccountHolder
from paylink.payments import service as payments
from paylink.payments.models import Inquiry
from paylink.shared.audit import Actor
from paylink.shared.models import AuditLog


def pay(db: Session, inquiry: Inquiry, holder: AccountHolder, key: str = "one-tap-123"):
    return payments.pay(db, inquiry, key, Actor(id=holder.id, type="CUSTOMER"))


def test_the_block_is_checked_before_the_limits(
    db: Session,
    sara: AccountHolder,
    make_inquiry,
    fund,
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

    fund(sara, "20000.00")

    payment = pay(db, make_inquiry(sara, amount=Decimal("10001.00")), sara)

    assert payment.status == "REJECTED"
    assert payment.rejection_reason == "ACCOUNT_BLOCKED"


def test_the_single_limit_is_checked_before_the_daily_limit(
    db: Session,
    sara: AccountHolder,
    make_payment,
    make_inquiry,
    fund,
) -> None:
    make_payment(sara, status="COMPLETED", amount=Decimal("4900.00"), fee=Decimal("0.00"))
    fund(sara, "20000.00")

    payment = pay(db, make_inquiry(sara, amount=Decimal("10001.00")), sara)

    assert payment.status == "REJECTED"
    assert payment.rejection_reason == "EXCEEDS_SINGLE_LIMIT"


def test_the_daily_limit_starts_at_cairo_midnight(
    db: Session,
    sara: AccountHolder,
    make_payment,
    make_inquiry,
    fund,
) -> None:
    cairo = ZoneInfo("Africa/Cairo")
    midnight = datetime.now(cairo).replace(hour=0, minute=0, second=0, microsecond=0)

    yesterday = make_payment(
        sara, status="COMPLETED", amount=Decimal("4900.00"), fee=Decimal("0.00")
    )
    yesterday.created_at = midnight.astimezone(UTC) - timedelta(minutes=1)
    db.flush()

    fund(sara, "500.00")

    payment = pay(db, make_inquiry(sara, amount=Decimal("200.00")), sara)

    assert payment.status == "FUNDS_HELD"


def test_the_velocity_window_ignores_payments_older_than_a_minute(
    db: Session,
    sara: AccountHolder,
    make_payment,
    make_inquiry,
    fund,
) -> None:
    cutoff = datetime.now(UTC) - timedelta(seconds=61)

    for _ in range(5):
        old = make_payment(sara, status="COMPLETED")
        old.created_at = cutoff
        db.flush()

    fund(sara, "500.00")

    payment = pay(db, make_inquiry(sara), sara)

    assert payment.status == "FUNDS_HELD"


def test_the_velocity_window_counts_rejected_payments(
    db: Session,
    sara: AccountHolder,
    make_payment,
    make_inquiry,
    fund,
) -> None:
    # A-5: an attacker cannot hide attempts by making every one of them fail.
    for _ in range(5):
        make_payment(sara, status="REJECTED")

    fund(sara, "500.00")

    payment = pay(db, make_inquiry(sara), sara)

    assert payment.status == "REJECTED"
    assert payment.rejection_reason == "VELOCITY_BLOCKED"


def test_the_single_limit_allows_exactly_the_limit(
    db: Session,
    make_customer,
    make_inquiry,
    fund,
) -> None:
    verified = make_customer("01000000004", name="Verified", level="VERIFIED")

    fund(verified, "10001.00")

    payment = pay(
        db, make_inquiry(verified, amount=Decimal("10000.00"), fee=Decimal("0.00")), verified
    )

    assert payment.status == "FUNDS_HELD"


def test_the_daily_limit_allows_exactly_the_limit(
    db: Session,
    sara: AccountHolder,
    make_payment,
    make_inquiry,
    fund,
) -> None:
    make_payment(sara, status="COMPLETED", amount=Decimal("4800.00"), fee=Decimal("0.00"))
    fund(sara, "500.00")

    payment = pay(db, make_inquiry(sara, amount=Decimal("200.00"), fee=Decimal("0.00")), sara)

    assert payment.status == "FUNDS_HELD"


def test_the_seventh_payment_sees_the_velocity_block(
    db: Session,
    sara: AccountHolder,
    make_payment,
    make_inquiry,
    fund,
) -> None:
    for _ in range(5):
        make_payment(sara, status="COMPLETED")

    fund(sara, "500.00")

    sixth = pay(db, make_inquiry(sara), sara)

    assert sixth.rejection_reason == "VELOCITY_BLOCKED"

    seventh = pay(db, make_inquiry(sara), sara, key="one-tap-124")

    assert seventh.status == "REJECTED"
    assert seventh.rejection_reason == "ACCOUNT_BLOCKED"


def test_the_velocity_block_is_an_audited_admin_action(
    db: Session,
    sara: AccountHolder,
    make_payment,
    make_inquiry,
    fund,
) -> None:
    for _ in range(5):
        make_payment(sara, status="COMPLETED")

    fund(sara, "500.00")

    sixth = pay(db, make_inquiry(sara), sara)

    audit = db.scalars(
        select(AuditLog).where(
            AuditLog.audit_type == "ADMIN",
            AuditLog.entity_id == sara.id,
        )
    ).one()

    assert audit.actor_id is None
    assert audit.actor_type == "SYSTEM"
    assert audit.action == "BLOCK_ACCOUNT"
    assert audit.reason_code == "VELOCITY"
    assert audit.entity_type == "account_holder"
    assert audit.after_state is not None
    assert audit.after_state["reason_code"] == "VELOCITY"
    assert audit.details is not None
    assert audit.details["payment_id"] == str(sixth.id)
    assert audit.details["payments_in_window"] == 6


def test_the_velocity_block_lasts_ten_minutes(
    db: Session,
    sara: AccountHolder,
    make_payment,
    make_inquiry,
    fund,
) -> None:
    for _ in range(5):
        make_payment(sara, status="COMPLETED")

    fund(sara, "500.00")
    pay(db, make_inquiry(sara), sara)

    block = db.scalars(select(AccountBlock).where(AccountBlock.account_holder_id == sara.id)).one()

    assert block.blocked_until - block.blocked_from == timedelta(minutes=10)


def test_five_payments_in_the_window_are_allowed(
    db: Session,
    sara: AccountHolder,
    make_payment,
    make_inquiry,
    fund,
) -> None:
    # Four earlier attempts plus this one make five: BR-8 blocks only when the count is above five.
    for _ in range(4):
        make_payment(sara, status="COMPLETED")

    fund(sara, "500.00")

    payment = pay(db, make_inquiry(sara), sara)

    assert payment.status == "FUNDS_HELD"
