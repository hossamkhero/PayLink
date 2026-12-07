"""Money: exact EGP amounts with 2 decimal places (BR-12, BR-13).

Amounts are plain Decimals, so they go straight into DECIMAL(12,2) columns. Build every amount
with money(), which refuses floats and rounds half up to the piaster.
"""

from decimal import ROUND_HALF_UP, Decimal

type Money = Decimal

PIASTER = Decimal("0.01")
ZERO = Decimal("0.00")


def money(value: Decimal | int | str) -> Money:
    # bool is an int subclass and float would carry binary rounding errors; neither is money.
    if isinstance(value, float | bool):
        raise TypeError(f"money must be a Decimal, int or str, not {type(value).__name__}")

    return Decimal(value).quantize(PIASTER, rounding=ROUND_HALF_UP)


def percent_of(amount: Money, rate: Decimal) -> Money:
    """rate is a fraction: 0.015 is 1.5%."""
    return money(amount * rate)
