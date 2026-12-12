"""FR-16: the fee for each kind of service, and what a promotion does to it (US-17, BR-3 to BR-6).

Each test is one acceptance criterion or one edge of a rule, read through fees.quote(): the same
function payments calls for a bill inquiry (US-09).
"""

from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from paylink.catalog.models import BillerService
from paylink.fees import service as fees
from paylink.fees.models import FeeRule, FeeTier
from paylink.shared.errors import Unprocessable


def fee_for(db: Session, service: BillerService, amount: str, **kwargs) -> Decimal:
    return fees.quote(db, service, Decimal(amount), **kwargs).service_fee


# Fixed fees (BR-3)


def test_an_electricity_bill_of_350_costs_2_50_and_totals_352_50(
    db: Session, electricity: BillerService
) -> None:
    quote = fees.quote(db, electricity, Decimal("350.00"))

    assert quote.service_fee == Decimal("2.50")
    assert quote.total == Decimal("352.50")


def test_a_water_bill_costs_the_same_fixed_2_50(db: Session, water: BillerService) -> None:
    assert fee_for(db, water, "80.00") == Decimal("2.50")


def test_a_fixed_fee_does_not_depend_on_the_amount(db: Session, electricity: BillerService) -> None:
    assert fee_for(db, electricity, "5.00") == fee_for(db, electricity, "9999.00")


# Percentage fees (BR-4, BR-13)


def test_a_mobile_top_up_of_20_pays_the_1_00_minimum(db: Session, mobile: BillerService) -> None:
    # 1.5% of 20.00 is 0.30, below the minimum, so the minimum wins.
    assert fee_for(db, mobile, "20.00") == Decimal("1.00")


def test_a_mobile_top_up_above_the_minimum_pays_1_5_percent(
    db: Session, mobile: BillerService
) -> None:
    assert fee_for(db, mobile, "200.00") == Decimal("3.00")


def test_a_mobile_fee_just_above_the_minimum_is_the_percentage(
    db: Session, mobile: BillerService
) -> None:
    assert fee_for(db, mobile, "100.00") == Decimal("1.50")


def test_a_mobile_fee_rounds_half_up_to_the_piaster(db: Session, mobile: BillerService) -> None:
    # 1.5% of 103.00 is exactly 1.545; half up gives 1.55, where half-even would give 1.54.
    assert fee_for(db, mobile, "103.00") == Decimal("1.55")


# Tiered fees (BR-5)


@pytest.mark.parametrize(
    ("amount", "fee"),
    [
        ("150.00", "2.00"),
        ("200.00", "2.00"),
        ("200.01", "4.00"),
        ("250.00", "4.00"),
    ],
)
def test_an_internet_bill_pays_the_fee_of_its_tier(
    db: Session, internet: BillerService, amount: str, fee: str
) -> None:
    assert fee_for(db, internet, amount) == Decimal(fee)


# Promotions (BR-6)


def test_an_active_promotion_on_a_biller_makes_its_services_free(
    db: Session, water: BillerService, make_promotion
) -> None:
    promotion = make_promotion(biller_id=water.biller_id)

    quote = fees.quote(db, water, Decimal("80.00"))

    assert quote.service_fee == Decimal("0.00")
    assert quote.total == Decimal("80.00")
    assert quote.promotion_id == promotion.id


def test_an_active_promotion_on_one_service_makes_it_free(
    db: Session, water: BillerService, make_promotion
) -> None:
    promotion = make_promotion(service=water)

    quote = fees.quote(db, water, Decimal("80.00"))

    assert quote.service_fee == Decimal("0.00")
    assert quote.promotion_id == promotion.id


def test_a_promotion_can_set_a_reduced_fee_instead_of_zero(
    db: Session, water: BillerService, make_promotion
) -> None:
    make_promotion(service=water, fee_override="1.00")

    assert fee_for(db, water, "80.00") == Decimal("1.00")


def test_a_promotion_never_makes_a_bill_cost_more(
    db: Session, water: BillerService, make_promotion
) -> None:
    make_promotion(service=water, fee_override="5.00")

    quote = fees.quote(db, water, Decimal("80.00"))

    assert quote.service_fee == Decimal("2.50")
    assert quote.promotion_id is None
    assert quote.snapshot["promotion"] is None


def test_a_promotion_for_one_biller_leaves_other_billers_alone(
    db: Session, water: BillerService, electricity: BillerService, make_promotion
) -> None:
    make_promotion(biller_id=water.biller_id)

    quote = fees.quote(db, electricity, Decimal("350.00"))

    assert quote.service_fee == Decimal("2.50")
    assert quote.promotion_id is None


@pytest.mark.parametrize(
    "window",
    [
        {"starts_in": timedelta(hours=1), "ends_in": timedelta(hours=2)},
        {"starts_in": timedelta(hours=-2), "ends_in": timedelta(hours=-1)},
    ],
    ids=["not started yet", "already ended"],
)
def test_a_promotion_outside_its_dates_does_not_apply(
    db: Session, water: BillerService, make_promotion, window: dict[str, timedelta]
) -> None:
    make_promotion(service=water, **window)

    quote = fees.quote(db, water, Decimal("80.00"))

    assert quote.service_fee == Decimal("2.50")
    assert quote.promotion_id is None


def test_a_switched_off_promotion_does_not_apply(
    db: Session, water: BillerService, make_promotion
) -> None:
    make_promotion(service=water, active=False)

    assert fee_for(db, water, "80.00") == Decimal("2.50")


def test_a_promotion_covers_both_its_first_and_last_instant(
    db: Session, water: BillerService, make_promotion
) -> None:
    promotion = make_promotion(service=water)

    at_start = fee_for(db, water, "80.00", at=promotion.starts_at)
    at_end = fee_for(db, water, "80.00", at=promotion.ends_at)
    after_end = fee_for(db, water, "80.00", at=promotion.ends_at + timedelta(microseconds=1))

    assert (at_start, at_end, after_end) == (Decimal("0.00"), Decimal("0.00"), Decimal("2.50"))


def test_the_best_of_two_overlapping_promotions_wins(
    db: Session, water: BillerService, make_promotion
) -> None:
    make_promotion(service=water, fee_override="1.00")
    cheaper = make_promotion(biller_id=water.biller_id, fee_override="0.50")

    quote = fees.quote(db, water, Decimal("80.00"))

    assert quote.service_fee == Decimal("0.50")
    assert quote.promotion_id == cheaper.id


# What a payment keeps from the quote


def test_the_quote_names_the_rule_that_priced_it(db: Session, electricity: BillerService) -> None:
    rule = db.scalars(select(FeeRule).where(FeeRule.biller_service_id == electricity.id)).one()

    quote = fees.quote(db, electricity, Decimal("350.00"))

    assert quote.fee_rule_id == rule.id
    assert quote.promotion_id is None


def test_the_snapshot_keeps_the_rule_so_old_payments_survive_a_rule_change(
    db: Session, mobile: BillerService
) -> None:
    quote = fees.quote(db, mobile, Decimal("200.00"))

    assert quote.snapshot == {
        "fee_type": "PERCENTAGE",
        "amount": "200.00",
        "percentage": "0.0150",
        "min_fee": "1.00",
        "service_fee": "3.00",
        "promotion": None,
    }


def test_the_snapshot_of_a_rule_without_a_minimum_keeps_it_null(
    db: Session, make_service: Callable[..., BillerService]
) -> None:
    service = make_service("MOBILE", "PERCENTAGE", percentage="0.0150")

    quote = fees.quote(db, service, Decimal("200.00"))

    assert quote.snapshot["min_fee"] is None


def test_the_snapshot_of_a_promotion_names_it(
    db: Session, water: BillerService, make_promotion
) -> None:
    promotion = make_promotion(service=water, fee_override="0.00")

    quote = fees.quote(db, water, Decimal("80.00"))

    assert quote.snapshot["service_fee"] == "0.00"
    assert quote.snapshot["promotion"] == {"id": str(promotion.id), "fee_override": "0.00"}


def test_the_snapshot_of_a_tiered_fee_keeps_the_tier(db: Session, internet: BillerService) -> None:
    quote = fees.quote(db, internet, Decimal("250.00"))

    assert quote.snapshot["fee_type"] == "TIERED"
    assert quote.snapshot["tier"] == {"min_amount": "200.01", "max_amount": None, "fee": "4.00"}


# Bad input


@pytest.mark.parametrize("amount", ["0.00", "-5.00"])
def test_an_amount_that_is_not_positive_has_no_quote(
    db: Session, electricity: BillerService, amount: str
) -> None:
    with pytest.raises(Unprocessable) as error:
        fees.quote(db, electricity, Decimal(amount))

    assert error.value.code == "INVALID_AMOUNT"


def test_a_service_without_a_fee_rule_cannot_be_quoted(
    db: Session, electricity: BillerService
) -> None:
    rule = db.scalars(select(FeeRule).where(FeeRule.biller_service_id == electricity.id)).one()

    db.delete(rule)
    db.flush()

    with pytest.raises(Unprocessable) as error:
        fees.quote(db, electricity, Decimal("350.00"))

    assert error.value.code == "FEE_RULE_NOT_FOUND"


def test_the_quote_uses_the_clock_when_no_time_is_given(
    db: Session, water: BillerService, make_promotion
) -> None:
    make_promotion(service=water, starts_in=timedelta(minutes=-1))

    assert fee_for(db, water, "80.00") == Decimal("0.00")


def test_a_fee_type_nobody_implemented_cannot_be_quoted(
    db: Session, make_service: Callable[..., BillerService]
) -> None:
    service = make_service("INTERNET", "FLAT_RATE_PLUS")

    with pytest.raises(Unprocessable) as error:
        fees.quote(db, service, Decimal("100.00"))

    assert error.value.code == "FEE_TYPE_UNKNOWN"


@pytest.mark.parametrize(
    ("category", "fee_type"),
    [("ELECTRICITY", "FIXED"), ("MOBILE", "PERCENTAGE")],
    ids=["fixed without an amount", "percentage without a rate"],
)
def test_a_rule_missing_what_its_type_needs_cannot_be_quoted(
    db: Session, make_service: Callable[..., BillerService], category: str, fee_type: str
) -> None:
    service = make_service(category, fee_type)

    with pytest.raises(Unprocessable) as error:
        fees.quote(db, service, Decimal("100.00"))

    assert error.value.code == "FEE_RULE_INCOMPLETE"


def test_an_amount_no_tier_covers_cannot_be_quoted(db: Session, internet: BillerService) -> None:
    rule = db.scalars(select(FeeRule).where(FeeRule.biller_service_id == internet.id)).one()

    db.execute(delete(FeeTier).where(FeeTier.fee_rule_id == rule.id))

    with pytest.raises(Unprocessable) as error:
        fees.quote(db, internet, Decimal("100.00"))

    assert error.value.code == "FEE_TIER_NOT_FOUND"
