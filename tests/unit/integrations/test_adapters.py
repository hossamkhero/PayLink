from decimal import Decimal
from xml.etree import ElementTree as ET

from paylink.integrations.aquaco.adapter import AquaCoAdapter
from paylink.integrations.base import BillerAccepted, BillerPending, PayRequest
from paylink.integrations.electroco.adapter import ElectroCoAdapter
from paylink.integrations.topupnet.adapter import TopUpNetAdapter


class FakeResponse:
    def __init__(self, payload=None, content=b""):
        self.payload = payload or {}
        self.content = content

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


def test_electroco_v2_converts_egp_to_piasters_and_uses_signed_v2_payload(monkeypatch):
    captured = {}

    def request(method, url, **kwargs):
        captured.update(method=method, url=url, **kwargs)
        return FakeResponse({"status": "paid", "transaction_id": "EC-1"})

    monkeypatch.setattr("paylink.integrations.electroco.adapter.httpx.request", request)
    adapter = ElectroCoAdapter(
        {"base_url": "http://electro.test", "signing_secret": "secret"}, 10
    )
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


def test_electroco_v2_inquiry_converts_piasters_to_exact_egp(monkeypatch):
    monkeypatch.setattr(
        "paylink.integrations.electroco.adapter.httpx.request",
        lambda *args, **kwargs: FakeResponse(
            {
                "status": "found",
                "bill_reference": "B-1",
                "amount_piasters": 35025,
            }
        ),
    )
    adapter = ElectroCoAdapter({}, 10)

    result = adapter.inquire({"meterNumber": "M-1"})

    assert result.amount_due == Decimal("350.25")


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


def test_topupnet_acceptance_is_pending_until_callback(monkeypatch):
    monkeypatch.setattr(
        "paylink.integrations.topupnet.adapter.httpx.post",
        lambda *args, **kwargs: FakeResponse(
            {"status": "accepted", "topup_id": "TN-1"}
        ),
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
