"""FR-10 / US-11: the same idempotency key makes the duplicate charge nothing.

The key is scoped to the account holder. The payment and its key commit together, so a duplicate
that arrives while the first is still being processed gets the same payment (HC1).
"""

import threading
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.accounts.models import AccountHolder
from paylink.catalog.models import Biller, BillerService
from paylink.fees.models import FeeRule
from paylink.payments import service as payments
from paylink.payments.models import IdempotencyRecord, Payment
from paylink.shared.auth import hash_password

AMOUNT = Decimal("350.00")
FEE = Decimal("2.50")
TOTAL = Decimal("352.50")
KEY = "one-tap-123"


@dataclass(frozen=True)
class Context:
    holder_id: UUID
    wallet_id: UUID
    biller_service_id: UUID
    fee_rule_id: UUID


def make_context(db: Session, holder: AccountHolder) -> Context:
    """The catalog and fee rows a payment needs, all pointing at this holder's wallet."""
    suffix = uuid4().hex[:8]
    biller = Biller(
        code=f"ELECTROCO-{suffix}",
        name="ElectroCo",
        protocol="REST",
        adapter_key="electroco",
        config={},
    )

    db.add(biller)
    db.flush()

    biller_service = BillerService(
        biller_id=biller.id,
        code="ELECTRICITY",
        name="Electricity",
        category="ELECTRICITY",
        required_fields=["meterNumber"],
    )

    db.add(biller_service)
    db.flush()

    fee_rule = FeeRule(
        biller_service_id=biller_service.id,
        fee_type="FIXED",
        fixed_amount=FEE,
    )

    db.add(fee_rule)
    db.flush()

    return Context(
        holder_id=holder.id,
        wallet_id=accounts.wallet_of(db, holder.id).id,
        biller_service_id=biller_service.id,
        fee_rule_id=fee_rule.id,
    )


def new_payment(context: Context) -> Payment:
    """A fresh payment with the same payload every time; only its reference differs."""
    return Payment(
        reference=uuid4().hex,
        account_holder_id=context.holder_id,
        wallet_id=context.wallet_id,
        biller_service_id=context.biller_service_id,
        input_fields={"meterNumber": "123"},
        amount=AMOUNT,
        service_fee=FEE,
        total=TOTAL,
        fee_rule_id=context.fee_rule_id,
        fee_snapshot={"fee_type": "FIXED", "fixed_amount": str(FEE)},
    )


def test_the_same_key_returns_the_first_payment(db: Session, sara: AccountHolder) -> None:
    context = make_context(db, sara)
    calls = 0

    def create() -> Payment:
        nonlocal calls
        calls += 1

        return new_payment(context)

    first = payments.submit_payment(db, sara.id, KEY, create)
    second = payments.submit_payment(db, sara.id, KEY, create)

    assert second.id == first.id
    assert calls == 1
    assert (
        db.scalar(
            select(func.count()).select_from(Payment).where(Payment.account_holder_id == sara.id)
        )
        == 1
    )
    assert (
        db.scalar(
            select(func.count())
            .select_from(IdempotencyRecord)
            .where(IdempotencyRecord.account_holder_id == sara.id)
        )
        == 1
    )


def test_a_different_key_creates_a_second_payment(db: Session, sara: AccountHolder) -> None:
    context = make_context(db, sara)
    first = payments.submit_payment(db, sara.id, KEY, lambda: new_payment(context))
    second = payments.submit_payment(db, sara.id, "another-key", lambda: new_payment(context))

    assert second.id != first.id
    assert (
        db.scalar(
            select(func.count()).select_from(Payment).where(Payment.account_holder_id == sara.id)
        )
        == 2
    )


def test_the_key_is_scoped_to_the_account_holder(
    db: Session, sara: AccountHolder, make_customer
) -> None:
    other = make_customer("01000000002", name="Omar")
    first = payments.submit_payment(db, sara.id, KEY, lambda: new_payment(make_context(db, sara)))
    second = payments.submit_payment(
        db, other.id, KEY, lambda: new_payment(make_context(db, other))
    )

    assert second.id != first.id


def test_a_duplicate_returns_the_payment_while_it_is_in_flight(
    db: Session, sara: AccountHolder
) -> None:
    context = make_context(db, sara)
    first = payments.submit_payment(db, sara.id, KEY, lambda: new_payment(context))
    first.status = "SENT_TO_BILLER"
    db.flush()

    duplicate = payments.submit_payment(db, sara.id, KEY, lambda: new_payment(context))

    assert duplicate.id == first.id
    assert duplicate.status == "SENT_TO_BILLER"


def test_a_failed_creation_does_not_claim_the_key(db: Session, sara: AccountHolder) -> None:
    context = make_context(db, sara)

    def fail() -> Payment:
        raise RuntimeError("biller lookup failed")

    with pytest.raises(RuntimeError):
        payments.submit_payment(db, sara.id, KEY, fail)

    payments.submit_payment(db, sara.id, KEY, lambda: new_payment(context))

    assert (
        db.scalar(
            select(func.count()).select_from(Payment).where(Payment.account_holder_id == sara.id)
        )
        == 1
    )
    assert (
        db.scalar(
            select(func.count())
            .select_from(IdempotencyRecord)
            .where(IdempotencyRecord.account_holder_id == sara.id)
        )
        == 1
    )


def test_two_concurrent_duplicates_create_one_payment(engine: Engine) -> None:
    with Session(engine) as setup, setup.begin():
        holder = AccountHolder(
            type="CUSTOMER",
            name="Concurrent",
            phone="01000007777",
            password_hash=hash_password("x"),
            verification_level="BASIC",
        )

        setup.add(holder)
        setup.flush()
        accounts.open_wallet(setup, "CUSTOMER", holder=holder)
        context = make_context(setup, holder)
        holder_id = holder.id

    start = threading.Barrier(2)
    ids: list[UUID] = []

    def submit() -> None:
        with Session(engine) as session, session.begin():
            start.wait()
            payment = payments.submit_payment(session, holder_id, KEY, lambda: new_payment(context))
            ids.append(payment.id)

    threads = [threading.Thread(target=submit) for _ in range(2)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    assert len(ids) == 2
    assert len(set(ids)) == 1

    with Session(engine) as check:
        assert (
            check.scalar(
                select(func.count())
                .select_from(Payment)
                .where(Payment.account_holder_id == holder_id)
            )
            == 1
        )
        assert (
            check.scalar(
                select(func.count())
                .select_from(IdempotencyRecord)
                .where(IdempotencyRecord.account_holder_id == holder_id)
            )
            == 1
        )
