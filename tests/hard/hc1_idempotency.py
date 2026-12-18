"""HC1 / US-11: a duplicate submission charges the customer exactly once.

Three shapes of the same request: the same key twice in a row, the same key while the first is still
in flight, and a different key for the same bill. The key decides, not the payload. The payment and
its key are written together, so a duplicate either finds the committed key or loses the unique-key
race and is answered with the winner's payment (BR-18).

The in-flight case commits its rows from its own sessions, so it can't use the rolled-back `db`
fixtures; this file builds those rows itself (`top_up`, `add_inquiry`). The other cases use the
shared fixtures in tests/conftest.py.
"""

import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.accounts.models import AccountHolder, LedgerEntry
from paylink.catalog.models import Biller, BillerService
from paylink.fees.models import FeeRule
from paylink.integrations import registry
from paylink.integrations.base import BillerAccepted, BillerAdapter, PayRequest
from paylink.payments import service as payments
from paylink.payments.models import Inquiry, Payment
from paylink.shared.audit import SYSTEM, Actor
from paylink.shared.auth import hash_password

KEY = "one-tap-123"
AMOUNT = Decimal("350.00")
FEE = Decimal("2.50")
TOTAL = Decimal("352.50")


class _AcceptingElectroCo(BillerAdapter):
    def inquire(self, input_fields):
        raise NotImplementedError

    def pay(self, request: PayRequest):
        return BillerAccepted(biller_reference=f"EC-{request.reference}")

    def check_status(self, reference: str):
        raise NotImplementedError


@pytest.fixture(autouse=True)
def _stub_electroco():
    registry.load_adapters()
    previous = registry.ADAPTERS.get("electroco")
    registry.ADAPTERS["electroco"] = _AcceptingElectroCo

    yield

    if previous is None:
        registry.ADAPTERS.pop("electroco", None)
    else:
        registry.ADAPTERS["electroco"] = previous


def submit(client: TestClient, inquiry: Inquiry, key: str = KEY):
    return client.post(
        "/payments",
        json={"inquiry_id": str(inquiry.id)},
        headers={"Idempotency-Key": key},
    )


def payments_of(db: Session, holder: AccountHolder) -> int:
    return db.scalar(
        select(func.count()).select_from(Payment).where(Payment.account_holder_id == holder.id)
    )


def entries_for(db: Session, payment_id: UUID) -> list[LedgerEntry]:
    return list(db.scalars(select(LedgerEntry).where(LedgerEntry.payment_id == payment_id)))


def test_the_same_key_twice_charges_once(
    sara_client: TestClient,
    sara: AccountHolder,
    fund,
    db: Session,
) -> None:
    fund(sara, "500.00")
    inquiry = add_inquiry(db, sara)

    first = submit(sara_client, inquiry)
    second = submit(sara_client, inquiry)

    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert first.json()["status"] == second.json()["status"] == "COMPLETED"

    payment_id = UUID(first.json()["id"])

    assert payments_of(db, sara) == 1

    wallet = accounts.wallet_of(db, sara.id).id
    wallet_entries = [e for e in entries_for(db, payment_id) if e.wallet_id == wallet]

    assert [e.entry_type for e in wallet_entries] == ["HOLD", "CHARGE"]

    balance = accounts.balance(db, wallet)

    assert balance.available == Decimal("147.50")
    assert balance.held == Decimal("0.00")


def test_the_same_key_while_the_first_is_in_flight_charges_once(engine: Engine) -> None:
    with Session(engine) as setup, setup.begin():
        holder = AccountHolder(
            type="CUSTOMER",
            name="Racer",
            phone="01000001111",
            password_hash=hash_password("x"),
            verification_level="BASIC",
        )

        setup.add(holder)
        setup.flush()
        accounts.open_wallet(setup, "CUSTOMER", holder=holder)
        top_up(setup, holder, Decimal("500.00"))
        inquiry = add_inquiry(setup, holder)
        holder_id = holder.id
        inquiry_id = inquiry.id

    start = threading.Barrier(2)
    results: list[tuple[UUID, str]] = []
    failures: list[BaseException] = []
    actor = Actor(id=holder_id, type="CUSTOMER")

    def race() -> None:
        try:
            with Session(engine) as session, session.begin():
                inquiry = session.get(Inquiry, inquiry_id)
                assert inquiry is not None
                start.wait()
                payment = payments.pay(session, inquiry, KEY, actor)
                results.append((payment.id, payment.status))
        except BaseException as error:
            failures.append(error)

    threads = [threading.Thread(target=race) for _ in range(2)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    assert failures == []
    assert len(results) == 2
    assert {payment_id for payment_id, _ in results} == {results[0][0]}
    assert {status for _, status in results} == {"FUNDS_HELD"}

    with Session(engine) as check:
        count = check.scalar(
            select(func.count()).select_from(Payment).where(Payment.inquiry_id == inquiry_id)
        )

        assert count == 1

        [entry] = check.scalars(
            select(LedgerEntry).where(LedgerEntry.payment_id == results[0][0])
        ).all()

        assert entry.entry_type == "HOLD"
        assert entry.held_delta == TOTAL

        wallet = accounts.wallet_of(check, holder_id)
        balance = accounts.balance(check, wallet.id)

        assert balance.available == Decimal("147.50")
        assert balance.held == TOTAL


def test_a_different_key_cannot_charge_the_same_inquiry_twice(
    sara_client: TestClient,
    sara: AccountHolder,
    fund,
    db: Session,
) -> None:
    """A-10: the payload is an inquiry, and one inquiry is paid once. A key is not a bill."""
    fund(sara, "1000.00")
    inquiry = add_inquiry(db, sara)

    first = submit(sara_client, inquiry, key="first")
    second = submit(sara_client, inquiry, key="second")

    assert first.status_code == 201, first.text
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "INQUIRY_ALREADY_PAID"

    assert payments_of(db, sara) == 1

    wallet = accounts.wallet_of(db, sara.id).id
    wallet_entries = [e for e in entries_for(db, UUID(first.json()["id"])) if e.wallet_id == wallet]

    assert [e.entry_type for e in wallet_entries] == ["HOLD", "CHARGE"]


def test_a_new_key_with_a_new_inquiry_is_a_second_payment(
    sara_client: TestClient,
    sara: AccountHolder,
    fund,
    db: Session,
) -> None:
    """Deduplication is by key, not by payload: the same bill on purpose takes a new inquiry."""
    fund(sara, "1000.00")

    first = submit(sara_client, add_inquiry(db, sara), key="first")
    second = submit(sara_client, add_inquiry(db, sara), key="second")

    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]
    assert payments_of(db, sara) == 2


def top_up(setup: Session, holder: AccountHolder, amount: Decimal) -> None:
    wallet = accounts.wallet_of(setup, holder.id)
    clearing = accounts.system_wallet(setup, "TOPUP_CLEARING")

    accounts.post(
        setup,
        [
            accounts.Movement(clearing.id, "TOPUP", available_delta=-amount),
            accounts.Movement(wallet.id, "TOPUP", available_delta=amount),
        ],
        reason_code="TOPUP_CARD",
        actor=SYSTEM,
    )


def add_inquiry(setup: Session, holder: AccountHolder) -> Inquiry:
    suffix = uuid4().hex[:8]
    biller = Biller(
        code=f"ELECTROCO-{suffix}",
        name="ElectroCo",
        protocol="REST",
        adapter_key="electroco",
        config={},
    )

    setup.add(biller)
    setup.flush()

    biller_service = BillerService(
        biller_id=biller.id,
        code="ELECTRICITY",
        name="Electricity",
        category="ELECTRICITY",
        required_fields=["meterNumber"],
    )

    setup.add(biller_service)
    setup.flush()

    fee_rule = FeeRule(
        biller_service_id=biller_service.id,
        fee_type="FIXED",
        fixed_amount=FEE,
    )

    setup.add(fee_rule)
    setup.flush()

    inquiry = Inquiry(
        account_holder_id=holder.id,
        biller_service_id=biller_service.id,
        input_fields={"meterNumber": "123"},
        amount_due=AMOUNT,
        service_fee=FEE,
        total=TOTAL,
        fee_rule_id=fee_rule.id,
        fee_snapshot={"fee_type": "FIXED", "fixed_amount": str(FEE)},
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )

    setup.add(inquiry)
    setup.flush()

    return inquiry
