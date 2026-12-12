"""FR-17: the commission an agent earns on a payment's service fee (US-18, BR-7).

Whether to credit it at all is payments' decision: only a COMPLETED payment earns one. This module
only says how much, so these tests check the amount and the rate it came from.
"""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from paylink.accounts.models import AccountHolder
from paylink.fees import service as fees


def make_agent(commission_rate: str | None = None) -> AccountHolder:
    rate = None if commission_rate is None else Decimal(commission_rate)

    return AccountHolder(
        type="AGENT",
        name="Agent",
        phone="01000000009",
        password_hash="unused",
        commission_rate=rate,
    )


def test_an_agent_earns_40_percent_of_the_service_fee(db: Session) -> None:
    commission = fees.commission(db, make_agent(), Decimal("2.50"))

    assert commission.amount == Decimal("1.00")
    assert commission.rate == Decimal("0.40")


@pytest.mark.parametrize(
    ("fee", "amount"),
    [
        ("4.00", "1.60"),
        ("2.00", "0.80"),
        ("1.00", "0.40"),
        ("1.55", "0.62"),
    ],
)
def test_the_commission_follows_every_fee_the_platform_charges(
    db: Session, fee: str, amount: str
) -> None:
    assert fees.commission(db, make_agent(), Decimal(fee)).amount == Decimal(amount)


def test_a_free_payment_earns_no_commission(db: Session) -> None:
    # A promotion made the fee 0.00; 40% of nothing is nothing, not a cost to PayLink.
    assert fees.commission(db, make_agent(), Decimal("0.00")).amount == Decimal("0.00")


def test_an_agent_with_their_own_rate_earns_that_rate(db: Session) -> None:
    commission = fees.commission(db, make_agent("0.5000"), Decimal("2.50"))

    assert commission.rate == Decimal("0.5000")
    assert commission.amount == Decimal("1.25")


def test_the_commission_rounds_half_up_to_the_piaster(db: Session) -> None:
    # 35% of 0.30 is exactly 0.105; half up gives 0.11, where half-even would give 0.10.
    assert fees.commission(db, make_agent("0.3500"), Decimal("0.30")).amount == Decimal("0.11")
