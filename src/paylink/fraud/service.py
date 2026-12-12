"""Fraud checks: an ordered chain of rules that can refuse a payment (US-19, US-20; BR-1, BR-2).

Every rule returns a reason code or None. The first reason wins, so the order is a product
decision: account-level abuse (a block, then velocity) is checked before the amount rules, and the
wallet's hold remains the authority on whether the money is actually there.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from paylink.accounts.models import AccountBlock, AccountHolder, LimitPolicy
from paylink.payments.models import Payment
from paylink.payments.states import PaymentStatus
from paylink.shared.audit import SYSTEM, record_admin
from paylink.shared.config import get_settings

Rule = Callable[[Session, Payment], str | None]


def check(db: Session, payment: Payment) -> str | None:
    """The first rule that refuses payment, or None.

    The account row must be locked **before the payment row is inserted** (see `lock_account`);
    `pay()` does that. Locking only here, after the insert, is not enough: the insert's foreign key
    holds a key-share lock on the same account and a concurrent submission can deadlock upgrading
    it. Re-acquiring the lock here is a no-op for the caller's transaction.
    """
    lock_account(db, payment.account_holder_id)

    for rule in RULES:
        reason = rule(db, payment)
        if reason is not None:
            return reason

    return None


def lock_account(db: Session, account_holder_id: UUID) -> None:
    """Serialize this account's submissions without locking anything else.

    `FOR NO KEY UPDATE`, not `FOR UPDATE`: the payment row's foreign key already holds a
    `FOR KEY SHARE` lock on this account, and upgrading it would deadlock two submissions that
    inserted their payments first. This mode still makes them queue behind each other.
    """
    db.execute(
        select(AccountHolder.id)
        .where(AccountHolder.id == account_holder_id)
        .with_for_update(key_share=True)
    ).scalar_one()


def blocked(db: Session, payment: Payment) -> str | None:
    now = datetime.now(UTC)

    # A block with no end is the manual kind; one with an end is active until that moment.
    active = db.scalar(
        select(AccountBlock.id)
        .where(
            AccountBlock.account_holder_id == payment.account_holder_id,
            or_(AccountBlock.blocked_until.is_(None), AccountBlock.blocked_until > now),
        )
        .limit(1)
    )

    return None if active is None else "ACCOUNT_BLOCKED"


def velocity(db: Session, payment: Payment) -> str | None:
    settings = get_settings()
    cutoff = datetime.now(UTC) - timedelta(seconds=settings.velocity_window_seconds)
    count = db.scalar(
        select(func.count())
        .select_from(Payment)
        .where(
            Payment.account_holder_id == payment.account_holder_id,
            Payment.created_at >= cutoff,
        )
    )

    # The payment being checked is already a row, so the sixth attempt sees six payments.
    if count <= settings.velocity_max_payments:
        return None

    now = datetime.now(UTC)

    block = AccountBlock(
        account_holder_id=payment.account_holder_id,
        reason_code="VELOCITY",
        blocked_from=now,
        blocked_until=now + timedelta(minutes=settings.velocity_block_minutes),
    )

    db.add(block)
    db.flush()

    record_admin(
        db,
        SYSTEM,
        action="BLOCK_ACCOUNT",
        reason_code="VELOCITY",
        entity_type="account_holder",
        entity_id=payment.account_holder_id,
        after={
            "blocked_from": block.blocked_from,
            "blocked_until": block.blocked_until,
            "reason_code": block.reason_code,
        },
        details={"payment_id": str(payment.id), "payments_in_window": count},
    )

    return "VELOCITY_BLOCKED"


def single_limit(db: Session, payment: Payment) -> str | None:
    policy = limits_for(db, payment.account_holder_id)

    if payment.total > policy.single_limit:
        return "EXCEEDS_SINGLE_LIMIT"

    return None


def minimum_amount(db: Session, payment: Payment) -> str | None:
    if payment.total < get_settings().min_payment:
        return "BELOW_MINIMUM_AMOUNT"

    return None


def daily_limit(db: Session, payment: Payment) -> str | None:
    policy = limits_for(db, payment.account_holder_id)
    start, end = day_bounds_utc()
    spent = db.scalar(
        select(func.coalesce(func.sum(Payment.total), 0)).where(
            Payment.account_holder_id == payment.account_holder_id,
            Payment.status != PaymentStatus.REJECTED.value,
            Payment.created_at >= start,
            Payment.created_at < end,
        )
    )

    # A-3: every payment that was not rejected counts, including failed and refunded ones.
    if spent > policy.daily_limit:
        return "EXCEEDS_DAILY_LIMIT"

    return None


def limits_for(db: Session, account_holder_id: UUID) -> LimitPolicy:
    """The single and daily limits for this customer's verification level.

    A holder without a level (an agent) gets the stricter BASIC policy; the payer of a payment is
    always a customer, so this only covers bad data.
    """
    level = db.scalar(
        select(AccountHolder.verification_level).where(AccountHolder.id == account_holder_id)
    )
    policy = db.get(LimitPolicy, level or "BASIC")

    if policy is None:
        raise LookupError(f"no limit policy for {level!r}")

    return policy


def day_bounds_utc() -> tuple[datetime, datetime]:
    """Today's [start, end) in the configured business timezone, converted to UTC (A-4)."""
    local = ZoneInfo(get_settings().timezone)
    start = datetime.now(local).replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)

    return start.astimezone(UTC), end.astimezone(UTC)


# The order is deliberate: a block or a velocity burst explains the refusal before the amount does.
RULES: tuple[Rule, ...] = (blocked, velocity, single_limit, minimum_amount, daily_limit)
