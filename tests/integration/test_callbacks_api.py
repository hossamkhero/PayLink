"""Integration tests for TopUpNet callback ingestion and BillerCallLog recording."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.fees.models import FeeRule
from paylink.integrations import service as integrations
from paylink.integrations.base import BillerAccepted, BillerAdapter, BillerResult, PayRequest
from paylink.integrations.models import BillerCallbackLog, BillerCallLog
from paylink.payments.models import Payment
from paylink.shared.audit import SYSTEM


class StubAdapter(BillerAdapter):
    def inquire(self, input_fields: dict[str, str]) -> BillerResult:
        return BillerAccepted(biller_reference="B-1", amount_due=Decimal("50.00"))

    def pay(self, request: PayRequest) -> BillerResult:
        return BillerAccepted(biller_reference="TX-1")

    def check_status(self, reference: str) -> BillerResult:
        return BillerAccepted(biller_reference="TX-1")


def _make_topup_payment(db: Session, sara, make_biller, make_biller_service) -> Payment:
    biller = make_biller("TopUpNet")
    svc = make_biller_service(biller, code="MOBILE_TOPUP", required_fields=["phoneNumber"])
    rule = FeeRule(biller_service_id=svc.id, fee_type="FIXED", fixed_amount=Decimal("1.00"))

    db.add(rule)
    db.flush()

    payment = Payment(
        reference="PL-TOPUP-1",
        account_holder_id=sara.id,
        wallet_id=accounts.wallet_of(db, sara.id).id,
        biller_service_id=svc.id,
        input_fields={"phoneNumber": "01000000000"},
        amount=Decimal("50.00"),
        service_fee=Decimal("1.00"),
        total=Decimal("51.00"),
        fee_rule_id=rule.id,
        fee_snapshot={"fee_type": "FIXED", "fixed_amount": "1.00"},
        status="SENT_TO_BILLER",
    )

    db.add(payment)
    db.flush()
    accounts.hold(
        db,
        payment.wallet_id,
        payment.total,
        actor=SYSTEM,
        payment_id=payment.id,
        correlation_id=payment.correlation_id,
    )

    return payment


def test_integrations_service_logs_request_body_and_outcome(db: Session, make_biller) -> None:
    biller = make_biller("ElectroCo")
    result = integrations.inquire(db, biller, {"meterNumber": "123"}, adapter=StubAdapter({}, 10))

    assert isinstance(result, BillerAccepted)

    row = db.scalar(select(BillerCallLog).where(BillerCallLog.biller_id == biller.id))

    assert row is not None
    assert row.operation == "INQUIRY"
    assert row.outcome == "ACCEPTED"
    assert '"meterNumber": "123"' in row.request_body


def test_unknown_callback_is_logged_as_ignored_and_not_duplicate(
    client: TestClient, db: Session
) -> None:
    response = client.post(
        "/callbacks/topupnet",
        json={"reference": "PL-NO-SUCH", "status": "success", "eventId": "EV-404"},
    )

    assert response.status_code == 200, response.text

    body = response.json()

    assert body["accepted"] is True
    assert body["duplicate"] is False
    assert body["processing_result"] == "IGNORED_UNKNOWN_REFERENCE"


def test_duplicate_callback_is_recorded_once_as_applied_and_once_as_duplicate(
    client: TestClient, db: Session, sara, fund, make_biller, make_biller_service
) -> None:
    fund(sara, "100.00")
    payment = _make_topup_payment(db, sara, make_biller, make_biller_service)
    payload = {
        "reference": payment.reference,
        "status": "success",
        "biller_reference": "TN-1",
        "eventId": "EV-1",
    }

    first = client.post("/callbacks/topupnet", json=payload)
    second = client.post("/callbacks/topupnet", json=payload)

    assert first.status_code == 200
    assert first.json()["duplicate"] is False
    assert first.json()["processing_result"] == "APPLIED"
    assert second.status_code == 200
    assert second.json()["duplicate"] is True
    assert second.json()["processing_result"] == "IGNORED_DUPLICATE"

    rows = db.scalars(
        select(BillerCallbackLog)
        .where(BillerCallbackLog.payment_id == payment.id)
        .order_by(BillerCallbackLog.received_at)
    ).all()

    assert [row.processing_result for row in rows] == ["APPLIED", "IGNORED_DUPLICATE"]

    db.refresh(payment)

    assert payment.status == "COMPLETED"
    bal = accounts.balance(db, payment.wallet_id)
    assert (bal.available, bal.held) == (Decimal("49.00"), Decimal("0.00"))


def test_callback_history_requires_support_or_admin_role(
    client: TestClient, sara_client: TestClient, support_client: TestClient
) -> None:
    assert client.get("/callbacks/topupnet/PL-ANY").status_code == 401
    assert sara_client.get("/callbacks/topupnet/PL-ANY").status_code == 403
    assert support_client.get("/callbacks/topupnet/PL-ANY").status_code == 200
