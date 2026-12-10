"""HC4 / US-19 AC3: two payments race for a balance that covers one.

100.00 available, two 80.00 payments at the same moment. Exactly one is FUNDS_HELD, the other is
REJECTED for insufficient funds, and available never goes negative. The hold's wallet lock is the
authority; the fraud chain's account lock is what makes the daily and velocity counts stable, and
it has to be taken before the payment insert or the rows' foreign-key locks deadlock.
"""

import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.accounts.models import AccountHolder, LedgerEntry
from paylink.catalog.models import Biller, BillerService
from paylink.fees.models import FeeRule
from paylink.payments import service as payments
from paylink.payments.models import Inquiry, Payment
from paylink.shared.audit import SYSTEM, Actor
from paylink.shared.auth import hash_password

AMOUNT = Decimal("77.50")
FEE = Decimal("2.50")
TOTAL = Decimal("80.00")


def fund(setup: Session, holder: AccountHolder, amount: Decimal) -> None:
    wallet = accounts.wallet_of(setup, holder.id)
    clearing = accounts.system_wallet(setup, "TOPUP_CLEARING")

    accounts.post(
        setup,
        [
            accounts.Movement(clearing.id, "TOPUP", available_delta=-amount),
            accounts.Movement(wallet.id, "TOPUP", available_delta=amount),
        ],
        reason_code="TOPUP_CARD",
        actor=SYSTEM,
    )


def make_inquiry(setup: Session, holder: AccountHolder) -> UUID:
    suffix = uuid4().hex[:8]
    biller = Biller(
        code=f"ELECTROCO-{suffix}",
        name="ElectroCo",
        protocol="REST",
        adapter_key="electroco",
        config={},
    )

    setup.add(biller)
    setup.flush()

    service = BillerService(
        biller_id=biller.id,
        code="ELECTRICITY",
        name="Electricity",
        category="ELECTRICITY",
        required_fields=["meterNumber"],
    )

    setup.add(service)
    setup.flush()

    fee_rule = FeeRule(
        biller_service_id=service.id,
        fee_type="FIXED",
        fixed_amount=FEE,
    )

    setup.add(fee_rule)
    setup.flush()

    inquiry = Inquiry(
        account_holder_id=holder.id,
        biller_service_id=service.id,
        input_fields={"meterNumber": "123"},
        amount_due=AMOUNT,
        service_fee=FEE,
        total=TOTAL,
        fee_rule_id=fee_rule.id,
        fee_snapshot={"fee_type": "FIXED", "fixed_amount": str(FEE)},
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )

    setup.add(inquiry)
    setup.flush()

    return inquiry.id


def test_two_payments_cannot_spend_the_same_hundred_pounds(engine: Engine) -> None:
    with Session(engine) as setup, setup.begin():
        holder = AccountHolder(
            type="CUSTOMER",
            name="Concurrent",
            phone="01000008888",
            password_hash=hash_password("x"),
            verification_level="BASIC",
        )

        setup.add(holder)
        setup.flush()
        accounts.open_wallet(setup, "CUSTOMER", holder=holder)
        fund(setup, holder, Decimal("100.00"))

        holder_id = holder.id
        inquiry_ids = [make_inquiry(setup, holder), make_inquiry(setup, holder)]

    start = threading.Barrier(2)
    results: list[tuple[UUID, str]] = []
    failures: list[BaseException] = []
    actor = Actor(id=holder_id, type="CUSTOMER")

    def submit(inquiry_id: UUID, key: str) -> None:
        try:
            with Session(engine) as session, session.begin():
                inquiry = session.get(Inquiry, inquiry_id)
                assert inquiry is not None
                start.wait()
                payment = payments.pay(session, inquiry, key, actor)
                results.append((payment.id, payment.status))
        except BaseException as error:
            failures.append(error)

    threads = [
        threading.Thread(target=submit, args=(inquiry_ids[0], "first")),
        threading.Thread(target=submit, args=(inquiry_ids[1], "second")),
    ]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    assert failures == []
    assert sorted(status for _, status in results) == ["FUNDS_HELD", "REJECTED"]

    with Session(engine) as check:
        rows = list(check.scalars(select(Payment).where(Payment.inquiry_id.in_(inquiry_ids))))

        assert len(rows) == 2
        assert sorted(row.status for row in rows) == ["FUNDS_HELD", "REJECTED"]

        rejected = next(row for row in rows if row.status == "REJECTED")

        assert rejected.rejection_reason == "INSUFFICIENT_FUNDS"
        assert (
            check.scalars(select(LedgerEntry).where(LedgerEntry.payment_id == rejected.id)).all()
            == []
        )

        wallet = accounts.wallet_of(check, holder_id)
        balance = accounts.balance(check, wallet.id)

        assert balance.available == Decimal("20.00")
        assert balance.held == TOTAL
