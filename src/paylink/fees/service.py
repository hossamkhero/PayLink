"""Use cases. This is the module's public interface: other modules call only this file."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from paylink.accounts.models import AccountHolder
from paylink.catalog.models import BillerService
from paylink.fees import repo
from paylink.fees.models import FeeRule, FeeTier, Promotion
from paylink.shared.config import get_settings
from paylink.shared.errors import Unprocessable
from paylink.shared.money import ZERO, Money, money, percent_of


@dataclass(frozen=True)
class FeeQuote:
    """What a bill costs, and everything a payment must remember about how that was decided.

    The snapshot is stored on the inquiry and the payment, so an admin changing a rule later
    never changes what an old payment says it was charged.
    """

    service_fee: Money
    total: Money
    fee_rule_id: UUID
    promotion_id: UUID | None
    snapshot: dict[str, Any]


@dataclass(frozen=True)
class Commission:
    """What an agent earns on one payment, and the rate that gave it (BR-7)."""

    rate: Decimal
    amount: Money


@dataclass(frozen=True)
class RuleFee:
    """The fee one rule gives for an amount, and the parts of the rule that gave it."""

    fee: Money
    details: dict[str, Any]


def quote(
    db: Session, service: BillerService, amount: Decimal, *, at: datetime | None = None
) -> FeeQuote:
    """The fee and total for paying `amount` to `service` (US-09, US-17, BR-3 to BR-6)."""
    if amount <= ZERO:
        raise Unprocessable("The amount must be more than zero.", code="INVALID_AMOUNT")

    amount = money(amount)
    rule = repo.rule_for(db, service.id)

    if rule is None:
        raise Unprocessable("This service has no fee rule.", code="FEE_RULE_NOT_FOUND")

    calculate = CALCULATORS.get(rule.fee_type)

    if calculate is None:
        raise Unprocessable(f"Unknown fee type {rule.fee_type}.", code="FEE_TYPE_UNKNOWN")

    from_rule = calculate(db, rule, amount)
    promotion = repo.best_promotion(db, service, at or datetime.now(UTC))

    # A promotion only counts when its fee is below the rule's; one that would cost more is ignored.
    if promotion is not None and money(promotion.fee_override) >= from_rule.fee:
        promotion = None

    fee = from_rule.fee if promotion is None else money(promotion.fee_override)

    snapshot = {
        "fee_type": rule.fee_type,
        "amount": str(amount),
        **from_rule.details,
        "service_fee": str(fee),
        "promotion": promotion_snapshot(promotion),
    }

    return FeeQuote(
        service_fee=fee,
        total=money(amount + fee),
        fee_rule_id=rule.id,
        promotion_id=None if promotion is None else promotion.id,
        snapshot=snapshot,
    )


def commission(db: Session, agent: AccountHolder, service_fee: Money) -> Commission:
    """The agent's share of a payment's service fee (US-18, BR-7, BR-13).

    The rate is the agent's own when they have one, else the platform's. Payments credits it only
    once the payment is COMPLETED.
    """
    rate = (
        get_settings().commission_rate if agent.commission_rate is None else agent.commission_rate
    )

    return Commission(rate=rate, amount=percent_of(service_fee, rate))


def fixed_fee(db: Session, rule: FeeRule, amount: Money) -> RuleFee:
    """BR-3: the same fee whatever the amount."""
    if rule.fixed_amount is None:
        raise incomplete(rule, "fixed_amount")

    return RuleFee(money(rule.fixed_amount), {"fixed_amount": str(rule.fixed_amount)})


def percentage_fee(db: Session, rule: FeeRule, amount: Money) -> RuleFee:
    """BR-4, BR-13: a share of the amount, rounded half up, but never below the minimum."""
    if rule.percentage is None:
        raise incomplete(rule, "percentage")

    fee = max(money(rule.min_fee or ZERO), percent_of(amount, rule.percentage))

    details = {
        "percentage": str(rule.percentage),
        "min_fee": None if rule.min_fee is None else str(rule.min_fee),
    }

    return RuleFee(fee, details)


def tiered_fee(db: Session, rule: FeeRule, amount: Money) -> RuleFee:
    """BR-5: the fee of the band the amount falls in, both band edges included."""
    tier = tier_for(repo.tiers_of(db, rule.id), amount)

    if tier is None:
        raise Unprocessable("No fee tier covers this amount.", code="FEE_TIER_NOT_FOUND")

    band = {
        "min_amount": str(tier.min_amount),
        "max_amount": None if tier.max_amount is None else str(tier.max_amount),
        "fee": str(tier.fee),
    }

    return RuleFee(money(tier.fee), {"tier": band})


def incomplete(rule: FeeRule, field: str) -> Unprocessable:
    """A rule whose type needs a value the admin never set: a setup error, not a server crash."""
    return Unprocessable(
        f"The {rule.fee_type} fee rule has no {field}.", code="FEE_RULE_INCOMPLETE"
    )


def tier_for(tiers: Sequence[FeeTier], amount: Money) -> FeeTier | None:
    for tier in tiers:
        # The top band has no maximum; every other band holds amounts up to and including it.
        if tier.min_amount <= amount and (tier.max_amount is None or amount <= tier.max_amount):
            return tier

    return None


def promotion_snapshot(promotion: Promotion | None) -> dict[str, str] | None:
    if promotion is None:
        return None

    return {"id": str(promotion.id), "fee_override": str(promotion.fee_override)}


# One calculator per fee_rule.fee_type. A new kind of fee is one function and one line here.
CALCULATORS: dict[str, Callable[[Session, FeeRule, Money], RuleFee]] = {
    "FIXED": fixed_fee,
    "PERCENTAGE": percentage_fee,
    "TIERED": tiered_fee,
}
