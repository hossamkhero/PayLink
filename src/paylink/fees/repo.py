"""Database queries for this module's tables."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from paylink.catalog.models import BillerService
from paylink.fees.models import FeeRule, FeeTier, Promotion


def rule_for(db: Session, biller_service_id: UUID) -> FeeRule | None:
    return db.scalar(select(FeeRule).where(FeeRule.biller_service_id == biller_service_id))


def tiers_of(db: Session, fee_rule_id: UUID) -> Sequence[FeeTier]:
    """The bands of a tiered rule, lowest first."""
    return db.scalars(
        select(FeeTier).where(FeeTier.fee_rule_id == fee_rule_id).order_by(FeeTier.min_amount)
    ).all()


def best_promotion(db: Session, service: BillerService, at: datetime) -> Promotion | None:
    """The cheapest switched-on promotion for this service, or its whole biller, running at `at`."""
    return db.scalars(
        select(Promotion)
        .where(
            Promotion.active,
            Promotion.starts_at <= at,
            Promotion.ends_at >= at,
            or_(
                Promotion.biller_service_id == service.id,
                Promotion.biller_id == service.biller_id,
            ),
        )
        .order_by(Promotion.fee_override, Promotion.id)
        .limit(1)
    ).first()
