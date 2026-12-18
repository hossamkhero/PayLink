"""Use cases. This is the module's public interface: other modules call only this file."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from paylink.accounts.models import AccountHolder
from paylink.catalog.models import Biller, BillerService
from paylink.fees import repo
from paylink.fees.models import FeeRule, FeeTier, Promotion
from paylink.shared.audit import Actor, record_admin
from paylink.shared.config import get_settings
from paylink.shared.errors import NotFound, Unprocessable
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


@dataclass(frozen=True)
class TierInput:
    min_amount: Decimal
    max_amount: Decimal | None
    fee: Decimal


def list_fee_rules(db: Session) -> Sequence[FeeRule]:
    """All configured service fee rules (FR-24)."""
    return db.scalars(select(FeeRule).order_by(FeeRule.biller_service_id)).all()


def upsert_fee_rule(
    db: Session,
    biller_service_id: UUID,
    fee_type: str,
    actor: Actor,
    *,
    fixed_amount: Decimal | None = None,
    percentage: Decimal | None = None,
    min_fee: Decimal | None = None,
    tiers: Sequence[TierInput] | None = None,
) -> FeeRule:
    """Create or update a service's fee rule without redeploying (FR-24)."""
    service = db.get(BillerService, biller_service_id)

    if service is None:
        raise NotFound("No biller service has that id.", code="SERVICE_NOT_FOUND")

    kind = fee_type.upper()

    if kind not in CALCULATORS:
        raise Unprocessable(f"Unknown fee type {kind}.", code="FEE_TYPE_UNKNOWN")

    if kind == "FIXED" and fixed_amount is None:
        raise Unprocessable("FIXED rule requires fixed_amount.", code="FEE_RULE_INCOMPLETE")

    if kind == "PERCENTAGE" and percentage is None:
        raise Unprocessable("PERCENTAGE rule requires percentage.", code="FEE_RULE_INCOMPLETE")

    if kind == "TIERED" and not tiers:
        raise Unprocessable("TIERED rule requires at least one tier.", code="FEE_RULE_INCOMPLETE")

    rule = repo.rule_for(db, biller_service_id)
    before = (
        None
        if rule is None
        else {
            "fee_type": rule.fee_type,
            "fixed_amount": rule.fixed_amount,
            "percentage": rule.percentage,
            "min_fee": rule.min_fee,
        }
    )

    if rule is None:
        rule = FeeRule(biller_service_id=biller_service_id, fee_type=kind)
        db.add(rule)

    rule.fee_type = kind
    rule.fixed_amount = None if fixed_amount is None else money(fixed_amount)
    rule.percentage = percentage
    rule.min_fee = None if min_fee is None else money(min_fee)
    db.flush()

    if kind == "TIERED" and tiers is not None:
        db.execute(delete(FeeTier).where(FeeTier.fee_rule_id == rule.id))

        for tier in tiers:
            db.add(
                FeeTier(
                    fee_rule_id=rule.id,
                    min_amount=money(tier.min_amount),
                    max_amount=None if tier.max_amount is None else money(tier.max_amount),
                    fee=money(tier.fee),
                )
            )

    record_admin(
        db,
        actor,
        action="UPDATE_FEE_RULE",
        reason_code="CONFIG_CHANGE",
        entity_type="fee_rule",
        entity_id=rule.id,
        before=before,
        after={
            "biller_service_id": str(biller_service_id),
            "fee_type": rule.fee_type,
            "fixed_amount": rule.fixed_amount,
            "percentage": rule.percentage,
            "min_fee": rule.min_fee,
        },
    )
    db.flush()

    return rule


def create_promotion(
    db: Session,
    *,
    starts_at: datetime,
    ends_at: datetime,
    actor: Actor,
    biller_id: UUID | None = None,
    biller_service_id: UUID | None = None,
    fee_override: Decimal = Decimal("0.00"),
) -> Promotion:
    """Create a promotion overriding the fee for one biller or one service (BR-6, FR-24)."""
    # A promotion must target exactly one of biller_id or biller_service_id.
    if (biller_id is None) == (biller_service_id is None):
        raise Unprocessable(
            "Provide either biller_id or biller_service_id, not both.", code="INVALID_PROMOTION"
        )

    if ends_at <= starts_at:
        raise Unprocessable("ends_at must be after starts_at.", code="INVALID_PROMOTION")

    if biller_id is not None and db.get(Biller, biller_id) is None:
        raise NotFound("No biller has that id.", code="BILLER_NOT_FOUND")

    if biller_service_id is not None and db.get(BillerService, biller_service_id) is None:
        raise NotFound("No biller service has that id.", code="SERVICE_NOT_FOUND")

    promo = Promotion(
        biller_id=biller_id,
        biller_service_id=biller_service_id,
        fee_override=money(fee_override),
        starts_at=starts_at,
        ends_at=ends_at,
        active=True,
    )

    db.add(promo)
    db.flush()
    record_admin(
        db,
        actor,
        action="CREATE_PROMOTION",
        reason_code="CONFIG_CHANGE",
        entity_type="promotion",
        entity_id=promo.id,
        after={
            "biller_id": str(biller_id) if biller_id else None,
            "biller_service_id": str(biller_service_id) if biller_service_id else None,
            "fee_override": promo.fee_override,
            "starts_at": starts_at,
            "ends_at": ends_at,
        },
    )

    return promo
