from decimal import Decimal

import pytest

from paylink.shared.money import money, percent_of


def test_money_keeps_two_decimals() -> None:
    assert money("350") == Decimal("350.00")
    assert str(money(2)) == "2.00"


def test_money_rounds_half_up() -> None:
    assert money("0.005") == Decimal("0.01")
    assert money("0.004") == Decimal("0.00")


def test_money_refuses_floats() -> None:
    with pytest.raises(TypeError):
        money(0.1)  # type: ignore[arg-type]


def test_percent_of_rounds_to_the_piaster() -> None:
    # 1.5% of 33.33 is 0.49995 (BR-4, BR-13).
    assert percent_of(money("33.33"), Decimal("0.015")) == Decimal("0.50")


def test_commission_is_forty_percent_of_the_fee() -> None:
    assert percent_of(money("2.50"), Decimal("0.40")) == Decimal("1.00")
