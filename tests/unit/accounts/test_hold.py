"""FR-12 / US-13: funds are held before the biller is called and released if the payment fails.

Amounts follow Sara's payment in docs/RULES.md: 500.00 available, a 352.50 total (350.00 + 2.50).
"""

import threading
from collections.abc import Callable
from decimal import Decimal

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from paylink.accounts import service
from paylink.accounts.models import AccountHolder
from paylink.accounts.service import Balance, Movement
from paylink.shared.audit import SYSTEM
from paylink.shared.auth import hash_password

TOTAL = Decimal("352.50")


@pytest.fixture
def sara_wallet(db: Session, sara: AccountHolder, fund: Callable[[AccountHolder, str], None]):
    fund(sara, "500.00")

    return service.wallet_of(db, sara.id)


def test_hold_moves_money_from_available_to_held(db: Session, sara_wallet) -> None:
    service.hold(db, sara_wallet.id, TOTAL, actor=SYSTEM)

    assert service.balance(db, sara_wallet.id) == Balance(Decimal("147.50"), Decimal("352.50"))


def test_hold_refuses_more_than_is_available(db: Session, sara_wallet) -> None:
    with pytest.raises(service.InsufficientFunds):
        service.hold(db, sara_wallet.id, Decimal("500.01"), actor=SYSTEM)

    assert service.balance(db, sara_wallet.id) == Balance(Decimal("500.00"), Decimal("0.00"))


def test_release_returns_the_hold_to_available(db: Session, sara_wallet) -> None:
    service.hold(db, sara_wallet.id, TOTAL, actor=SYSTEM)
    service.release(db, sara_wallet.id, TOTAL, actor=SYSTEM)

    assert service.balance(db, sara_wallet.id) == Balance(Decimal("500.00"), Decimal("0.00"))


def test_release_refuses_more_than_is_held(db: Session, sara_wallet) -> None:
    service.hold(db, sara_wallet.id, Decimal("100.00"), actor=SYSTEM)

    with pytest.raises(service.InsufficientFunds):
        service.release(db, sara_wallet.id, Decimal("100.01"), actor=SYSTEM)


def test_capture_charges_the_hold_and_pays_fee_income(db: Session, sara_wallet) -> None:
    fee_income = service.system_wallet(db, "FEE_INCOME")
    biller = service.open_wallet(db, "BILLER_PAYABLE")
    fee_before = service.balance(db, fee_income.id).available

    service.hold(db, sara_wallet.id, TOTAL, actor=SYSTEM)
    service.capture(
        db,
        sara_wallet.id,
        TOTAL,
        [
            Movement(biller.id, "CHARGE", available_delta=Decimal("350.00")),
            Movement(fee_income.id, "FEE", available_delta=Decimal("2.50")),
        ],
        actor=SYSTEM,
    )

    assert service.balance(db, sara_wallet.id) == Balance(Decimal("147.50"), Decimal("0.00"))
    assert service.balance(db, biller.id).available == Decimal("350.00")
    assert service.balance(db, fee_income.id).available == fee_before + Decimal("2.50")


def test_capture_credits_must_add_up_to_the_hold(db: Session, sara_wallet) -> None:
    fee_income = service.system_wallet(db, "FEE_INCOME")

    service.hold(db, sara_wallet.id, TOTAL, actor=SYSTEM)

    with pytest.raises(service.UnbalancedPosting):
        service.capture(
            db,
            sara_wallet.id,
            TOTAL,
            [Movement(fee_income.id, "FEE", available_delta=Decimal("2.50"))],
            actor=SYSTEM,
        )


def test_concurrent_holds_never_overdraw(engine: Engine) -> None:
    """BR-15 / HC4 at the ledger level: 100.00 available, two 80.00 holds at once, one wins."""
    with Session(engine) as setup, setup.begin():
        customer = AccountHolder(
            type="CUSTOMER",
            name="Concurrent",
            phone="01000009999",
            password_hash=hash_password("x"),
            verification_level="BASIC",
        )

        setup.add(customer)
        setup.flush()

        wallet = service.open_wallet(setup, "CUSTOMER", holder=customer)
        wallet_id = wallet.id
        clearing = service.system_wallet(setup, "TOPUP_CLEARING")

        service.post(
            setup,
            [
                Movement(clearing.id, "TOPUP", available_delta=Decimal("-100.00")),
                Movement(wallet_id, "TOPUP", available_delta=Decimal("100.00")),
            ],
            reason_code="TOPUP_CARD",
            actor=SYSTEM,
        )

    start = threading.Barrier(2)
    outcomes: list[str] = []

    def hold() -> None:
        with Session(engine) as session:
            start.wait()

            try:
                with session.begin():
                    service.hold(session, wallet_id, Decimal("80.00"), actor=SYSTEM)

                outcomes.append("held")
            except service.InsufficientFunds:
                outcomes.append("refused")

    threads = [threading.Thread(target=hold) for _ in range(2)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    with Session(engine) as check:
        final = service.balance(check, wallet_id)

    assert sorted(outcomes) == ["held", "refused"]
    assert final == Balance(Decimal("20.00"), Decimal("80.00"))
