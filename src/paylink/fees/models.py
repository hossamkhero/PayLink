"""This module's tables: fee rules, their tiers, and promotions."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from paylink.shared.db import RATE, Base, uuid_pk


class FeeRule(Base):
    """How one service is priced: FIXED uses fixed_amount, PERCENTAGE uses percentage and min_fee,
    TIERED uses its fee_tier rows."""

    __tablename__ = "fee_rule"

    id: Mapped[UUID] = uuid_pk()
    biller_service_id: Mapped[UUID] = mapped_column(ForeignKey("biller_service.id"), unique=True)
    fee_type: Mapped[str]
    fixed_amount: Mapped[Decimal | None]
    percentage: Mapped[Decimal | None] = mapped_column(RATE)
    min_fee: Mapped[Decimal | None]


class FeeTier(Base):
    """One band of a tiered rule. max_amount is empty for the open-ended top band."""

    __tablename__ = "fee_tier"

    id: Mapped[UUID] = uuid_pk()
    fee_rule_id: Mapped[UUID] = mapped_column(ForeignKey("fee_rule.id"))
    min_amount: Mapped[Decimal]
    max_amount: Mapped[Decimal | None]
    fee: Mapped[Decimal]


class Promotion(Base):
    """A fee override for one service or for every service of one biller (BR-6)."""

    __tablename__ = "promotion"
    __table_args__ = (
        # A promotion targets either one service or a whole biller, not both and not neither.
        CheckConstraint("(biller_service_id IS NULL) <> (biller_id IS NULL)", name="one_target"),
    )

    id: Mapped[UUID] = uuid_pk()
    biller_service_id: Mapped[UUID | None] = mapped_column(ForeignKey("biller_service.id"))
    biller_id: Mapped[UUID | None] = mapped_column(ForeignKey("biller.id"))
    fee_override: Mapped[Decimal] = mapped_column(default=Decimal("0.00"))
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]
    active: Mapped[bool] = mapped_column(default=True)
