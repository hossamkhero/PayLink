"""HC8 / US-08 AC1: adding NetCo works with zero changes outside integrations/."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.catalog.models import Biller, BillerService
from paylink.integrations import registry
from paylink.integrations.netco.adapter import NetCoAdapter


class _FakeResponse:
    def __init__(self, payload: dict[str, str]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, str]:
        return self._payload


def test_netco_biller_works_end_to_end_via_registry_and_tiered_fee(
    monkeypatch,
    sara_client: TestClient,
    sara,
    fund,
    db: Session,
) -> None:
    # Auto-discovered by load_adapters() without touching registry.py.
    adapter = registry.build_adapter("netco", {}, 10)
    assert isinstance(adapter, NetCoAdapter)

    biller = db.scalar(select(Biller).where(Biller.code == "NETCO"))
    assert biller is not None
    service = db.scalar(select(BillerService).where(BillerService.biller_id == biller.id))
    assert service is not None

    monkeypatch.setattr(
        "paylink.integrations.netco.adapter.httpx.get",
        lambda *a, **kw: _FakeResponse(
            {"status": "due", "invoice_id": "NC-INV-1", "amount_egp": "250.00"}
        ),
    )
    monkeypatch.setattr(
        "paylink.integrations.netco.adapter.httpx.post",
        lambda *a, **kw: _FakeResponse({"status": "paid", "receipt_id": "NC-REC-1"}),
    )

    inquiry = sara_client.post(
        "/inquiries",
        json={"biller_service_id": str(service.id), "input_fields": {"subscriberId": "SUB-1"}},
    )
    assert inquiry.status_code == 201, inquiry.text
    # BR-5: > 200 EGP internet bill gets 4.00 EGP fee.
    assert Decimal(inquiry.json()["service_fee"]) == Decimal("4.00")
    assert Decimal(inquiry.json()["total"]) == Decimal("254.00")

    fund(sara, "500.00")
    payment = sara_client.post(
        "/payments",
        json={"inquiry_id": inquiry.json()["id"]},
        headers={"Idempotency-Key": "hc8-netco-1"},
    )
    assert payment.status_code == 201, payment.text
    assert payment.json()["status"] == "COMPLETED"
    assert payment.json()["biller_reference"] == "NC-REC-1"

    bal = accounts.balance(db, accounts.wallet_of(db, sara.id).id)
    assert (bal.available, bal.held) == (Decimal("246.00"), Decimal("0.00"))
