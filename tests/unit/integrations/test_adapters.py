import hashlib
import hmac
from decimal import Decimal
from xml.etree import ElementTree as ET

import httpx
import pytest

from paylink.integrations import registry
from paylink.integrations.aquaco.adapter import AquaCoAdapter
from paylink.integrations.base import (
    BillerAccepted,
    BillerError,
    BillerPending,
    BillerRefused,
    BillerTimedOut,
    PayRequest,
)
from paylink.integrations.electroco.adapter import ElectroCoAdapter
from paylink.integrations.topupnet.adapter import TopUpNetAdapter


class FakeResponse:
    def __init__(self, payload=None, content=b""):
        self.payload = payload if payload is not None else {}
        self.content = content

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("electroco", ElectroCoAdapter),
        ("aquaco", AquaCoAdapter),
        ("topupnet", TopUpNetAdapter),
    ],
)
def test_registry_builds_all_three_launch_adapters(key, expected):
    adapter = registry.build_adapter(key, {}, 10)

    assert isinstance(adapter, expected)


def test_electroco_v2_converts_egp_to_piasters_and_uses_signed_v2_payload(monkeypatch):
    captured = {}

    def request(method, url, **kwargs):
        captured.update(method=method, url=url, **kwargs)

        return FakeResponse({"status": "paid", "transaction_id": "EC-1"})

    monkeypatch.setattr("paylink.integrations.electroco.adapter.httpx.request", request)

    adapter = ElectroCoAdapter({"base_url": "http://electro.test", "signing_secret": "secret"}, 10)
    result = adapter.pay(
        PayRequest(
            reference="PL-1",
            amount=Decimal("12.34"),
            input_fields={"meterNumber": "M-1"},
        )
    )

    assert isinstance(result, BillerAccepted)
    assert captured["url"] == "http://electro.test/v2/payments"
    assert b'"amount_piasters":1234' in captured["content"]
    assert b'"reference_id":"PL-1"' in captured["content"]
    assert len(captured["headers"]["X-ElectroCo-Signature"]) == 64


def test_electroco_v2_get_sends_empty_body_and_valid_signature(monkeypatch):
    captured = {}

    def request(method, url, **kwargs):
        captured.update(method=method, url=url, **kwargs)

        return FakeResponse({"status": "found", "bill_reference": "B-1", "amount_piasters": 35025})

    monkeypatch.setattr("paylink.integrations.electroco.adapter.httpx.request", request)

    adapter = ElectroCoAdapter({"signing_secret": "secret"}, 10)
    result = adapter.inquire({"meterNumber": "M-1"})
    expected_sig = hmac.new(b"secret", b"GET\n/v2/bills/M-1\n", hashlib.sha256).hexdigest()

    assert isinstance(result, BillerAccepted)
    assert result.amount_due == Decimal("350.25")
    assert captured["content"] is None
    assert "Content-Type" not in captured["headers"]
    assert captured["headers"]["X-ElectroCo-Signature"] == expected_sig


def test_electroco_handles_refusal_timeout_and_unexpected_status(monkeypatch):
    adapter = ElectroCoAdapter({}, 10)
    req = PayRequest(reference="PL-1", amount=Decimal("10.00"), input_fields={"meterNumber": "1"})

    monkeypatch.setattr(
        "paylink.integrations.electroco.adapter.httpx.request",
        lambda *a, **kw: FakeResponse(
            {"status": "failed", "error_code": "ALREADY_PAID", "message": "Already paid."}
        ),
    )

    refused = adapter.pay(req)

    assert isinstance(refused, BillerRefused)
    assert refused.raw_code == "ALREADY_PAID"

    monkeypatch.setattr(
        "paylink.integrations.electroco.adapter.httpx.request",
        lambda *a, **kw: FakeResponse({"status": "mystery"}),
    )

    assert isinstance(adapter.pay(req), BillerError)

    def boom(*a, **kw):
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr("paylink.integrations.electroco.adapter.httpx.request", boom)

    assert isinstance(adapter.pay(req), BillerTimedOut)


def test_electroco_inquiry_rejects_missing_amount_piasters(monkeypatch):
    monkeypatch.setattr(
        "paylink.integrations.electroco.adapter.httpx.request",
        lambda *a, **kw: FakeResponse({"status": "found"}),
    )

    adapter = ElectroCoAdapter({}, 10)

    assert isinstance(adapter.inquire({"meterNumber": "1"}), BillerError)


def test_aquaco_builds_soap_xml_and_maps_amount(monkeypatch):
    captured = {}

    def post(url, **kwargs):
        captured.update(url=url, **kwargs)
        xml = (
            b"<Envelope><Body><GetWaterBillResponse><BillRef>AQ-1</BillRef>"
            b"<AmountDue>120.00</AmountDue></GetWaterBillResponse></Body></Envelope>"
        )

        return FakeResponse(content=xml)

    monkeypatch.setattr("paylink.integrations.aquaco.adapter.httpx.post", post)

    adapter = AquaCoAdapter({}, 10)
    result = adapter.inquire({"accountNumber": "A-1"})
    request = ET.fromstring(captured["content"])

    assert isinstance(result, BillerAccepted)
    assert result.amount_due == Decimal("120.00")
    assert request.findtext(".//AccountNo") == "A-1"


def test_aquaco_maps_soap_fault_and_missing_pay_response(monkeypatch):
    adapter = AquaCoAdapter({}, 10)
    req = PayRequest(
        reference="PL-9", amount=Decimal("999.00"), input_fields={"accountNumber": "1"}
    )

    fault_xml = (
        b"<Envelope><Body><Fault><Code>AMOUNT_EXCEEDS_BILL</Code>"
        b"<Message>Too high.</Message></Fault></Body></Envelope>"
    )
    monkeypatch.setattr(
        "paylink.integrations.aquaco.adapter.httpx.post",
        lambda *a, **kw: FakeResponse(content=fault_xml),
    )

    refused = adapter.pay(req)

    assert isinstance(refused, BillerRefused)
    assert refused.raw_code == "AMOUNT_EXCEEDS_BILL"

    monkeypatch.setattr(
        "paylink.integrations.aquaco.adapter.httpx.post",
        lambda *a, **kw: FakeResponse(content=b"<Envelope><Body></Body></Envelope>"),
    )

    assert isinstance(adapter.pay(req), BillerError)


def test_topupnet_acceptance_is_pending_and_check_status_maps_states(monkeypatch):
    monkeypatch.setattr(
        "paylink.integrations.topupnet.adapter.httpx.post",
        lambda *args, **kwargs: FakeResponse({"status": "accepted", "topup_id": "TN-1"}),
    )

    adapter = TopUpNetAdapter({}, 10)
    request = PayRequest(
        reference="PL-2",
        amount=Decimal("50.00"),
        input_fields={"phoneNumber": "01000000000"},
        callback_url="http://paylink/callbacks/topupnet",
    )
    result = adapter.pay(request)

    assert isinstance(result, BillerPending)
    assert result.biller_reference == "TN-1"

    monkeypatch.setattr(
        "paylink.integrations.topupnet.adapter.httpx.post",
        lambda *args, **kwargs: FakeResponse({"status": "weird"}),
    )

    assert isinstance(adapter.pay(request), BillerError)

    monkeypatch.setattr(
        "paylink.integrations.topupnet.adapter.httpx.get",
        lambda *args, **kwargs: FakeResponse({"status": "pending"}),
    )

    assert isinstance(adapter.check_status("PL-2"), BillerPending)
