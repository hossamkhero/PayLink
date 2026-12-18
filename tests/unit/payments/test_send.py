"""FR-9: sending a held payment to the biller and mapping the answer (US-10).

The call itself belongs to integrations/; these tests give `send` a deliver function, so the
orchestration (state, money, reference, retries' bookkeeping) is proven without a real biller.
"""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.catalog.models import BillerService
from paylink.integrations import registry
from paylink.integrations.base import (
    BillerAccepted,
    BillerAdapter,
    BillerError,
    BillerPending,
    BillerRefused,
    BillerTimedOut,
    PayRequest,
)
from paylink.integrations.registry import ADAPTERS
from paylink.payments import service as payments
from paylink.payments.models import Payment
from paylink.payments.states import PaymentEvent
from paylink.shared.audit import SYSTEM
from paylink.shared.errors import Conflict


def held_payment(db: Session, payment: Payment) -> Payment:
    """The payment as pay() leaves it: the total is held, waiting for the biller."""
    accounts.hold(
        db,
        payment.wallet_id,
        payment.total,
        actor=SYSTEM,
        payment_id=payment.id,
        correlation_id=payment.correlation_id,
    )
    payments.transition(db, payment, PaymentEvent.FUNDS_HELD)

    return payment


def recorder(answer):
    """A deliver seam that keeps the arguments and returns the answer."""

    calls = []

    def deliver(db: Session, biller, request: PayRequest, *, payment_id) -> object:
        calls.append({"biller": biller, "request": request, "payment_id": payment_id})

        return answer

    return deliver, calls


def balances(db: Session, payment: Payment) -> tuple[Decimal, Decimal]:
    wallet = accounts.balance(db, payment.wallet_id)

    return wallet.available, wallet.held


def service_of(db: Session, payment: Payment) -> BillerService:
    return db.get(BillerService, payment.biller_service_id)


def test_an_accepted_payment_completes_and_charges_the_hold(
    db: Session, sara, fund, make_payment
) -> None:
    fund(sara, "500.00")
    payment = held_payment(db, make_payment(sara))
    deliver, calls = recorder(BillerAccepted(biller_reference="BILL-ACCEPTED"))
    fee_before = accounts.balance(db, accounts.system_wallet(db, "FEE_INCOME").id).available

    sent = payments.send(db, payment, deliver=deliver)

    assert sent is payment
    assert payment.status == "COMPLETED"
    assert payment.biller_reference == "BILL-ACCEPTED"
    assert payment.attempt_count == 1
    assert balances(db, payment) == (Decimal("147.50"), Decimal("0.00"))

    biller_wallet = accounts.biller_wallet(db, service_of(db, payment).biller_id)

    assert accounts.balance(db, biller_wallet.id).available == Decimal("350.00")
    assert accounts.balance(
        db, accounts.system_wallet(db, "FEE_INCOME").id
    ).available == fee_before + Decimal("2.50")

    # The biller is sent the amount owed, not the total the customer paid.
    assert len(calls) == 1
    assert calls[0]["request"].reference == payment.reference
    assert calls[0]["request"].amount == Decimal("350.00")
    assert calls[0]["request"].input_fields == {"meterNumber": "123"}
    assert calls[0]["payment_id"] == payment.id


def test_the_biller_row_reaches_the_deliver_function(db: Session, sara, fund, make_payment) -> None:
    fund(sara, "500.00")
    payment = held_payment(db, make_payment(sara))
    deliver, calls = recorder(BillerAccepted(biller_reference="BILL-1"))

    payments.send(db, payment, deliver=deliver)

    assert calls[0]["biller"].id == service_of(db, payment).biller_id


def test_a_refusal_refunds_the_hold_and_stores_the_reason(
    db: Session, sara, fund, make_payment
) -> None:
    fund(sara, "500.00")
    payment = held_payment(db, make_payment(sara))
    deliver, _ = recorder(BillerRefused(reason="The meter is disconnected."))
    fee_before = accounts.balance(db, accounts.system_wallet(db, "FEE_INCOME").id).available

    payments.send(db, payment, deliver=deliver)

    assert payment.status == "REFUNDED"
    assert payment.failure_reason == "The meter is disconnected."
    assert balances(db, payment) == (Decimal("500.00"), Decimal("0.00"))
    assert accounts.balance(db, accounts.system_wallet(db, "FEE_INCOME").id).available == fee_before


def test_a_timeout_leaves_the_payment_unknown_with_the_hold_kept(
    db: Session, sara, fund, make_payment
) -> None:
    fund(sara, "500.00")
    payment = held_payment(db, make_payment(sara))
    deliver, _ = recorder(BillerTimedOut(raw_code="TIMEOUT"))

    payments.send(db, payment, deliver=deliver)

    assert payment.status == "UNKNOWN"
    assert payment.biller_reference is None
    assert balances(db, payment) == (Decimal("147.50"), Decimal("352.50"))


def test_a_broken_call_is_treated_like_a_timeout(db: Session, sara, fund, make_payment) -> None:
    fund(sara, "500.00")
    payment = held_payment(db, make_payment(sara))
    deliver, _ = recorder(BillerError(message="connection refused"))

    payments.send(db, payment, deliver=deliver)

    assert payment.status == "UNKNOWN"
    assert balances(db, payment) == (Decimal("147.50"), Decimal("352.50"))


def test_a_pending_answer_waits_for_the_callback(db: Session, sara, fund, make_payment) -> None:
    fund(sara, "500.00")
    payment = held_payment(db, make_payment(sara))
    deliver, _ = recorder(BillerPending(biller_reference="BILL-PENDING"))

    payments.send(db, payment, deliver=deliver)

    assert payment.status == "SENT_TO_BILLER"
    assert payment.biller_reference == "BILL-PENDING"
    assert payment.attempt_count == 1
    assert balances(db, payment) == (Decimal("147.50"), Decimal("352.50"))


def test_a_payment_with_no_hold_is_not_sent(db: Session, sara, make_payment) -> None:
    payment = make_payment(sara)
    deliver, calls = recorder(BillerAccepted(biller_reference="BILL-1"))

    with pytest.raises(Conflict) as raised:
        payments.send(db, payment, deliver=deliver)

    assert raised.value.code == "PAYMENT_NOT_SENDABLE"
    assert calls == []
    assert payment.status == "INITIATED"


def test_a_payment_already_at_the_biller_is_not_sent_twice(
    db: Session, sara, fund, make_payment
) -> None:
    fund(sara, "500.00")
    payment = held_payment(db, make_payment(sara))
    payments.transition(db, payment, PaymentEvent.SENT_TO_BILLER)
    deliver, calls = recorder(BillerAccepted(biller_reference="BILL-1"))

    with pytest.raises(Conflict) as raised:
        payments.send(db, payment, deliver=deliver)

    assert raised.value.code == "PAYMENT_NOT_SENDABLE"
    assert calls == []
    assert payment.status == "SENT_TO_BILLER"


class FakeElectroCo(BillerAdapter):
    """The adapter the registry is asked for, so the default seam builds a real adapter."""

    answer = BillerAccepted(biller_reference="BILL-FAKE")
    seen: PayRequest | None = None

    def inquire(self, input_fields):  # pragma: no cover - not what this test exercises
        raise NotImplementedError

    def pay(self, request: PayRequest):
        FakeElectroCo.seen = request

        return self.answer

    def check_status(self, reference):  # pragma: no cover - FR-13
        raise NotImplementedError


@pytest.fixture
def fake_adapter():
    """Register FakeElectroCo for the catalog's adapter_key and take it out again."""
    registry.load_adapters()
    previous = ADAPTERS.get("electroco")
    ADAPTERS["electroco"] = FakeElectroCo
    FakeElectroCo.seen = None

    yield FakeElectroCo

    if previous is None:
        ADAPTERS.pop("electroco", None)
    else:
        ADAPTERS["electroco"] = previous


def test_the_default_seam_builds_the_billers_adapter(
    db: Session, sara, fund, make_payment, fake_adapter
) -> None:
    fund(sara, "500.00")
    payment = held_payment(db, make_payment(sara))

    payments.send(db, payment)

    assert fake_adapter.seen is not None
    assert fake_adapter.seen.reference == payment.reference
    assert payment.status == "COMPLETED"
    assert payment.biller_reference == "BILL-FAKE"


def test_sending_writes_the_transition_history(db: Session, sara, fund, make_payment) -> None:
    fund(sara, "500.00")
    payment = held_payment(db, make_payment(sara))
    deliver, _ = recorder(BillerAccepted(biller_reference="BILL-1"))

    payments.send(db, payment, deliver=deliver)

    states = [row.to_state for row in payments.history(db, payment.id)]

    assert states == ["FUNDS_HELD", "SENT_TO_BILLER", "COMPLETED"]
