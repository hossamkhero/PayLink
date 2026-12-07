from decimal import Decimal

import pytest

from paylink.integrations import registry
from paylink.integrations.base import (
    BillerAccepted,
    BillerAdapter,
    BillerRefused,
    BillerResult,
    PayRequest,
)


@registry.register("fake")
class FakeAdapter(BillerAdapter):
    def inquire(self, input_fields: dict[str, str]) -> BillerResult:
        return BillerAccepted(amount_due=Decimal("350.00"))

    def pay(self, request: PayRequest) -> BillerResult:
        return BillerRefused(raw_code="E42", reason="The bill is already paid.")

    def check_status(self, reference: str) -> BillerResult:
        return BillerAccepted(biller_reference=reference)


def test_build_adapter_finds_a_registered_adapter() -> None:
    adapter = registry.build_adapter("fake", config={"url": "http://fake"}, timeout_seconds=10)

    assert isinstance(adapter, FakeAdapter)
    assert adapter.config == {"url": "http://fake"}
    assert adapter.timeout_seconds == 10


def test_callers_see_only_biller_results() -> None:
    adapter = registry.build_adapter("fake", config={}, timeout_seconds=10)
    request = PayRequest(reference="PL-1", amount=Decimal("350.00"), input_fields={"meter": "1"})

    assert adapter.inquire({"meter": "1"}) == BillerAccepted(amount_due=Decimal("350.00"))
    assert isinstance(adapter.pay(request), BillerRefused)


def test_an_unknown_key_is_an_error() -> None:
    with pytest.raises(registry.UnknownAdapter):
        registry.build_adapter("nope", config={}, timeout_seconds=10)


def test_a_key_cannot_be_registered_twice() -> None:
    with pytest.raises(ValueError):

        @registry.register("fake")
        class Other(FakeAdapter):
            pass


def test_load_adapters_imports_every_biller_folder() -> None:
    registry.load_adapters()
