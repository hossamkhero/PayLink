"""US-09 / FR-8: an inquiry asks the biller what is owed, then freezes the fee and the total.

The HTTP test proves the customer's view. The biller call itself belongs to integrations/, which is
not written yet, so payments builds the adapter from the registry for now. These tests register a
fake adapter and prove the payments half: what is asked, what is stored, and what the customer sees.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paylink.catalog.models import Biller, BillerService
from paylink.fees.models import FeeRule
from paylink.integrations import registry
from paylink.integrations.base import (
    BillerAccepted,
    BillerAdapter,
    BillerError,
    BillerRefused,
    BillerResult,
    BillerTimedOut,
    PayRequest,
)
from paylink.payments.models import Inquiry
from paylink.shared.config import get_settings
from paylink.shared.money import money


class FakeBiller(BillerAdapter):
    """A biller that answers from its own config, so a test sets the answer on the row."""

    calls: list[dict[str, str]] = []

    def inquire(self, input_fields: dict[str, str]) -> BillerResult:
        FakeBiller.calls.append(input_fields)

        match self.config.get("answer", "accepted"):
            case "refused":
                return BillerRefused(reason=self.config.get("reason", "This bill is not payable."))
            case "timeout":
                return BillerTimedOut()
            case "error":
                return BillerError(message="connection refused")
            case _:
                return BillerAccepted(amount_due=money(self.config.get("amount_due", "350.00")))

    def pay(self, request: PayRequest) -> BillerResult:
        raise AssertionError("an inquiry must not call pay()")

    def check_status(self, reference: str) -> BillerResult:
        raise AssertionError("an inquiry must not call check_status()")


@pytest.fixture
def fake_adapter() -> str:
    """A registered adapter key the test biller can point at; removed afterwards."""
    key = f"fake-{uuid4().hex[:8]}"

    registry.ADAPTERS[key] = FakeBiller
    FakeBiller.calls = []

    yield key

    del registry.ADAPTERS[key]


@pytest.fixture
def payable(db: Session, fake_adapter: str):
    """payable(amount_due=..., answer=..., status=...): a service with a 2.50 fee rule."""

    def make(
        *,
        amount_due: str = "350.00",
        answer: str = "accepted",
        status: str = "ACTIVE",
        required_fields: list[str] | None = None,
    ) -> BillerService:
        suffix = uuid4().hex[:8]
        biller = Biller(
            code=f"FAKE-{suffix}",
            name="FakeCo",
            protocol="REST",
            adapter_key=fake_adapter,
            config={"answer": answer, "amount_due": amount_due},
        )

        db.add(biller)
        db.flush()

        service = BillerService(
            biller_id=biller.id,
            code="ELECTRICITY",
            name="Electricity",
            category="ELECTRICITY",
            required_fields=["meterNumber"] if required_fields is None else required_fields,
            status=status,
        )

        db.add(service)
        db.flush()

        db.add(
            FeeRule(
                biller_service_id=service.id,
                fee_type="FIXED",
                fixed_amount=Decimal("2.50"),
            )
        )
        db.flush()

        return service

    return make


def inquire(client: TestClient, service: BillerService, **fields: str):
    return client.post(
        "/inquiries",
        json={
            "biller_service_id": str(service.id),
            "input_fields": fields or {"meterNumber": "123"},
        },
    )


def inquiries_of(db: Session, holder_id: UUID) -> int:
    """Inquiries this holder started. Other tests commit their own, so scope the count."""
    return db.scalar(
        select(func.count()).select_from(Inquiry).where(Inquiry.account_holder_id == holder_id)
    )


def test_an_electricity_bill_is_quoted_with_its_fee(
    sara_client: TestClient,
    payable,
) -> None:
    service = payable(amount_due="350.00")

    response = inquire(sara_client, service)

    assert response.status_code == 201, response.text

    body = response.json()

    assert Decimal(body["amount_due"]) == Decimal("350.00")
    assert Decimal(body["service_fee"]) == Decimal("2.50")
    assert Decimal(body["total"]) == Decimal("352.50")
    assert FakeBiller.calls == [{"meterNumber": "123"}]


def test_the_inquiry_is_short_lived_and_freezes_the_quote(
    sara_client: TestClient,
    db: Session,
    sara,
    payable,
) -> None:
    service = payable()

    response = inquire(sara_client, service)

    assert response.status_code == 201, response.text

    body = response.json()
    inquiry = db.get(Inquiry, UUID(body["id"]))

    assert inquiry is not None
    assert inquiry.account_holder_id == sara.id
    assert inquiry.fee_snapshot["service_fee"] == "2.50"
    assert inquiry.biller_bill_ref is None

    expires = datetime.fromisoformat(body["expires_at"])
    left = expires - datetime.now(UTC)
    ttl = timedelta(minutes=get_settings().inquiry_ttl_minutes)

    assert ttl - timedelta(seconds=5) < left <= ttl


def test_a_missing_meter_number_never_reaches_the_biller(
    sara_client: TestClient,
    db: Session,
    sara,
    payable,
) -> None:
    service = payable()

    response = sara_client.post(
        "/inquiries",
        json={"biller_service_id": str(service.id), "input_fields": {}},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "REQUIRED_FIELD_MISSING"
    assert response.json()["error"]["details"]["fields"] == ["meterNumber"]
    assert FakeBiller.calls == []
    assert inquiries_of(db, sara.id) == 0


def test_a_disabled_service_cannot_start_an_inquiry(
    sara_client: TestClient,
    payable,
) -> None:
    service = payable(status="DISABLED")

    response = inquire(sara_client, service)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "SERVICE_DISABLED"
    assert FakeBiller.calls == []


def test_an_unknown_service_is_not_found(sara_client: TestClient) -> None:
    response = sara_client.post(
        "/inquiries",
        json={"biller_service_id": str(uuid4()), "input_fields": {"meterNumber": "123"}},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "SERVICE_NOT_FOUND"


def test_a_refused_bill_stores_no_inquiry(
    sara_client: TestClient,
    db: Session,
    sara,
    payable,
) -> None:
    service = payable(answer="refused")

    response = inquire(sara_client, service)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "BILLER_REFUSED"
    assert response.json()["error"]["message"] == "This bill is not payable."
    assert inquiries_of(db, sara.id) == 0


def test_a_biller_timeout_is_not_an_inquiry(
    sara_client: TestClient,
    db: Session,
    sara,
    payable,
) -> None:
    service = payable(answer="timeout")

    response = inquire(sara_client, service)

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "BILLER_TIMEOUT"
    assert inquiries_of(db, sara.id) == 0


def test_a_broken_biller_call_is_not_an_inquiry(
    sara_client: TestClient,
    db: Session,
    sara,
    payable,
) -> None:
    service = payable(answer="error")

    response = inquire(sara_client, service)

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "BILLER_UNAVAILABLE"
    assert inquiries_of(db, sara.id) == 0


def test_a_bill_of_zero_is_not_an_inquiry(
    sara_client: TestClient,
    db: Session,
    sara,
    payable,
) -> None:
    service = payable(amount_due="0.00")

    response = inquire(sara_client, service)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_AMOUNT"
    assert inquiries_of(db, sara.id) == 0


def test_an_inquiry_needs_a_login(client: TestClient, payable) -> None:
    service = payable()

    response = inquire(client, service)

    assert response.status_code == 401
