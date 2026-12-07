"""US-21 / FR-20: reading a payment and its history over HTTP.

The owner sees their own payment; support, admin and finance see anyone's; everyone else is told the
payment does not exist, so a reference is not a way to discover other people's payments.
"""

from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from paylink.accounts.models import AccountHolder
from paylink.payments.models import Payment
from paylink.payments.service import transition
from paylink.payments.states import PaymentEvent


def test_the_owner_reads_their_payment(sara_client: TestClient, payment: Payment) -> None:
    response = sara_client.get(f"/payments/{payment.reference}")

    assert response.status_code == 200, response.text

    body = response.json()

    assert body["reference"] == payment.reference
    assert body["status"] == "SENT_TO_BILLER"
    assert Decimal(body["amount"]) == Decimal("350.00")
    assert Decimal(body["service_fee"]) == Decimal("2.50")
    assert Decimal(body["total"]) == Decimal("352.50")


def test_a_customer_cannot_read_someone_elses_payment(
    client: TestClient,
    login_as,
    make_customer,
    payment: Payment,
) -> None:
    other = make_customer("01000000009", name="Omar")

    response = login_as(other.phone).get(f"/payments/{payment.reference}")

    # 404, not 403: a reference must not reveal that another customer's payment exists.
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PAYMENT_NOT_FOUND"


def test_support_reads_any_payment(make_staff, login_as, payment: Payment) -> None:
    staff = make_staff("support@paylink.local", role="SUPPORT")

    response = login_as(staff.email).get(f"/payments/{payment.reference}")

    assert response.status_code == 200, response.text
    assert response.json()["reference"] == payment.reference


def test_an_unknown_reference_is_not_found(sara_client: TestClient) -> None:
    response = sara_client.get(f"/payments/{uuid4().hex}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PAYMENT_NOT_FOUND"


def test_a_logged_out_caller_is_asked_to_log_in(client: TestClient, payment: Payment) -> None:
    response = client.get(f"/payments/{payment.reference}")

    assert response.status_code == 401


def test_the_history_lists_every_transition_in_order(
    sara_client: TestClient, db: Session, payment: Payment
) -> None:
    transition(db, payment, PaymentEvent.CONFIRMED)

    response = sara_client.get(f"/payments/{payment.reference}/history")

    assert response.status_code == 200, response.text

    rows = response.json()

    assert len(rows) == 1
    assert rows[0]["from_state"] == "SENT_TO_BILLER"
    assert rows[0]["to_state"] == "COMPLETED"
    assert rows[0]["event"] == "CONFIRMED"


def test_history_follows_the_life_cycle_in_order(
    sara_client: TestClient, db: Session, make_payment, sara: AccountHolder
) -> None:
    payment = make_payment(sara)

    for event in [PaymentEvent.FUNDS_HELD, PaymentEvent.SENT_TO_BILLER, PaymentEvent.CONFIRMED]:
        transition(db, payment, event)

    rows = sara_client.get(f"/payments/{payment.reference}/history").json()

    assert [row["to_state"] for row in rows] == ["FUNDS_HELD", "SENT_TO_BILLER", "COMPLETED"]
    assert [row["sequence"] for row in rows] == [1, 2, 3]


def test_history_of_a_stranger_is_not_found(
    client: TestClient, login_as, make_customer, payment: Payment
) -> None:
    other = make_customer("01000000008", name="Mona")

    response = login_as(other.phone).get(f"/payments/{payment.reference}/history")

    assert response.status_code == 404
