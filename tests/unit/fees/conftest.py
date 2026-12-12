"""Fixtures for the fee tests: a biller service priced the way docs/RULES.md prices it."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from paylink.catalog.models import Biller, BillerService
from paylink.fees.models import FeeRule, FeeTier, Promotion


@pytest.fixture
def make_service(db: Session) -> Callable[..., BillerService]:
    """make_service(category, fee_type, ...): a biller, one service and its fee rule.

    TIERED services get the internet bands from BR-5: 2.00 up to and including 200.00, then 4.00.
    """

    def make(
        category: str,
        fee_type: str,
        *,
        fixed_amount: str | None = None,
        percentage: str | None = None,
        min_fee: str | None = None,
        biller_name: str = "Biller",
    ) -> BillerService:
        biller = Biller(
            code=f"{biller_name.upper()}-{uuid4().hex[:8]}",
            name=biller_name,
            protocol="REST",
            adapter_key=biller_name.lower(),
            config={},
        )

        db.add(biller)
        db.flush()

        service = BillerService(
            biller_id=biller.id,
            code=category,
            name=category.title(),
            category=category,
            required_fields=[],
        )

        db.add(service)
        db.flush()

        rule = FeeRule(
            biller_service_id=service.id,
            fee_type=fee_type,
            fixed_amount=Decimal(fixed_amount) if fixed_amount else None,
            percentage=Decimal(percentage) if percentage else None,
            min_fee=Decimal(min_fee) if min_fee else None,
        )

        db.add(rule)
        db.flush()

        if fee_type == "TIERED":
            db.add_all(
                [
                    FeeTier(
                        fee_rule_id=rule.id,
                        min_amount=Decimal("0.00"),
                        max_amount=Decimal("200.00"),
                        fee=Decimal("2.00"),
                    ),
                    FeeTier(
                        fee_rule_id=rule.id,
                        min_amount=Decimal("200.01"),
                        max_amount=None,
                        fee=Decimal("4.00"),
                    ),
                ]
            )
            db.flush()

        return service

    return make


@pytest.fixture
def electricity(make_service: Callable[..., BillerService]) -> BillerService:
    """BR-3: a fixed 2.50."""
    return make_service("ELECTRICITY", "FIXED", fixed_amount="2.50", biller_name="ElectroCo")


@pytest.fixture
def water(make_service: Callable[..., BillerService]) -> BillerService:
    """BR-3: a fixed 2.50, and AquaCo is the biller a promotion can target (BR-6)."""
    return make_service("WATER", "FIXED", fixed_amount="2.50", biller_name="AquaCo")


@pytest.fixture
def mobile(make_service: Callable[..., BillerService]) -> BillerService:
    """BR-4: 1.5% of the amount, at least 1.00."""
    return make_service(
        "MOBILE", "PERCENTAGE", percentage="0.0150", min_fee="1.00", biller_name="TopUpNet"
    )


@pytest.fixture
def internet(make_service: Callable[..., BillerService]) -> BillerService:
    """BR-5: tiered."""
    return make_service("INTERNET", "TIERED", biller_name="NetCo")


@pytest.fixture
def make_promotion(db: Session) -> Callable[..., Promotion]:
    """make_promotion(service=... or biller_id=..., starts_in=..., ends_in=...): a fee override."""

    def make(
        *,
        service: BillerService | None = None,
        biller_id=None,
        fee_override: str = "0.00",
        starts_in: timedelta = timedelta(hours=-1),
        ends_in: timedelta = timedelta(hours=1),
        active: bool = True,
    ) -> Promotion:
        now = datetime.now(UTC)
        promotion = Promotion(
            biller_service_id=service.id if service else None,
            biller_id=biller_id,
            fee_override=Decimal(fee_override),
            starts_at=now + starts_in,
            ends_at=now + ends_in,
            active=active,
        )

        db.add(promotion)
        db.flush()

        return promotion

    return make
