"""US-21 / FR-20: support reads a payment with its biller and notification logs.

The trace is the one response the support story asks for: the payment, its full state history, the
biller request/response calls, the callbacks (duplicates included) and the notification log. The
logs are written by other modules; these tests seed them and prove the read side.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from paylink.accounts.models import AccountHolder
from paylink.catalog.models import BillerService
from paylink.integrations.models import BillerCallbackLog, BillerCallLog
from paylink.notifications.models import Notification
from paylink.payments.models import Payment
from paylink.payments.service import transition
from paylink.payments.states import PaymentEvent


def add_logs(db: Session, payment: Payment) -> None:
    """Insert one call, one callback and one notification for this payment."""
    service = db.get(BillerService, payment.biller_service_id)

    assert service is not None

    start = datetime.now(UTC) - timedelta(minutes=1)

    db.add_all(
        [
            BillerCallLog(
                biller_id=service.biller_id,
                payment_id=payment.id,
                inquiry_id=payment.inquiry_id,
                operation="PAY",
                request_body='{"amount":"352.50"}',
                response_body='{"status":"accepted"}',
                outcome="ACCEPTED",
                http_status=200,
                duration_ms=120,
                created_at=start,
            ),
            BillerCallLog(
                biller_id=service.biller_id,
                payment_id=payment.id,
                inquiry_id=payment.inquiry_id,
                operation="STATUS",
                request_body='{"reference":"PL-1"}',
                response_body='{"status":"pending"}',
                outcome="PENDING",
                http_status=200,
                duration_ms=90,
                created_at=start + timedelta(seconds=30),
            ),
            BillerCallbackLog(
                biller_id=service.biller_id,
                payment_id=payment.id,
                biller_reference="BILL-1",
                external_event_id="evt-1",
                callback_status="SUCCESS",
                dedupe_key="topupnet:evt-1",
                payload={"eventId": "evt-1"},
                processing_result="APPLIED",
                received_at=start + timedelta(seconds=45),
            ),
            Notification(
                payment_id=payment.id,
                account_holder_id=payment.account_holder_id,
                channel="SMS",
                message="Your payment is complete.",
                status="SENT",
                attempts=1,
                sent_at=start + timedelta(seconds=60),
                created_at=start + timedelta(seconds=50),
            ),
        ]
    )

    db.flush()


def test_support_reads_the_payment_and_every_log(
    support_client: TestClient, db: Session, payment: Payment
) -> None:
    transition(db, payment, PaymentEvent.CONFIRMED)
    add_logs(db, payment)

    response = support_client.get(f"/payments/{payment.reference}/trace")

    assert response.status_code == 200, response.text

    body = response.json()

    assert body["payment"]["reference"] == payment.reference
    assert body["payment"]["status"] == "COMPLETED"
    assert [row["to_state"] for row in body["state_history"]] == ["COMPLETED"]
    assert [row["operation"] for row in body["biller_calls"]] == ["PAY", "STATUS"]
    assert body["biller_calls"][0]["response_body"] == '{"status":"accepted"}'
    assert [row["dedupe_key"] for row in body["biller_callbacks"]] == ["topupnet:evt-1"]
    assert body["biller_callbacks"][0]["processing_result"] == "APPLIED"
    assert [row["channel"] for row in body["notifications"]] == ["SMS"]
    assert body["notifications"][0]["status"] == "SENT"


def test_a_payment_without_logs_returns_empty_sections(
    support_client: TestClient, payment: Payment
) -> None:
    response = support_client.get(f"/payments/{payment.reference}/trace")

    assert response.status_code == 200, response.text

    body = response.json()

    assert body["state_history"] == []
    assert body["biller_calls"] == []
    assert body["biller_callbacks"] == []
    assert body["notifications"] == []


def test_an_unknown_reference_is_not_found(support_client: TestClient, payment: Payment) -> None:
    response = support_client.get("/payments/does-not-exist/trace")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PAYMENT_NOT_FOUND"


def test_a_customer_cannot_read_the_raw_biller_logs(
    sara_client: TestClient, payment: Payment
) -> None:
    response = sara_client.get(f"/payments/{payment.reference}/trace")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


@pytest.mark.parametrize("role", ["ADMIN", "FINANCE"])
def test_staff_readers_can_search(
    role: str, make_staff, login_as, db: Session, payment: Payment
) -> None:
    staff = make_staff(f"{role.lower()}@paylink.local", role=role)
    add_logs(db, payment)

    response = login_as(staff.email).get(f"/payments/{payment.reference}/trace")

    assert response.status_code == 200, response.text
    assert response.json()["payment"]["reference"] == payment.reference


def test_the_trace_includes_the_inquiry_call(
    support_client: TestClient,
    db: Session,
    sara: AccountHolder,
    make_inquiry,
    payment: Payment,
) -> None:
    inquiry = make_inquiry(sara)

    payment.inquiry_id = inquiry.id
    db.flush()

    service = db.get(BillerService, payment.biller_service_id)

    assert service is not None

    db.add(
        BillerCallLog(
            biller_id=service.biller_id,
            payment_id=None,
            inquiry_id=inquiry.id,
            operation="INQUIRY",
            request_body='{"meterNumber":"123"}',
            response_body='{"amountDue":"350.00"}',
            outcome="ACCEPTED",
            http_status=200,
            duration_ms=80,
            created_at=datetime.now(UTC),
        )
    )
    db.flush()

    response = support_client.get(f"/payments/{payment.reference}/trace")

    assert response.status_code == 200, response.text
    assert [row["operation"] for row in response.json()["biller_calls"]] == ["INQUIRY"]
