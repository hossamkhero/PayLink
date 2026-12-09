"""The catalog rows, payments and inquiries every payments test needs."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.accounts.models import AccountHolder
from paylink.catalog.models import Biller, BillerService
from paylink.fees.models import FeeRule
from paylink.payments.models import Inquiry, Payment

AMOUNT = Decimal("350.00")
FEE = Decimal("2.50")
TOTAL = Decimal("352.50")


def build_catalog(db: Session) -> tuple[BillerService, FeeRule]:
    """An ElectroCo electricity service and the fixed 2.50 fee rule that quotes it."""
    suffix = uuid4().hex[:8]
    biller = Biller(
        code=f"ELECTROCO-{suffix}",
        name="ElectroCo",
        protocol="REST",
        adapter_key="electroco",
        config={},
    )

    db.add(biller)
    db.flush()

    biller_service = BillerService(
        biller_id=biller.id,
        code="ELECTRICITY",
        name="Electricity",
        category="ELECTRICITY",
        required_fields=["meterNumber"],
    )

    db.add(biller_service)
    db.flush()

    fee_rule = FeeRule(
        biller_service_id=biller_service.id,
        fee_type="FIXED",
        fixed_amount=FEE,
    )

    db.add(fee_rule)
    db.flush()

    return biller_service, fee_rule


def build_payment(
    db: Session,
    holder: AccountHolder,
    status: str = "INITIATED",
    *,
    amount: Decimal = AMOUNT,
    fee: Decimal = FEE,
) -> Payment:
    """A payment with the catalog rows it needs; the status is set directly, not transitioned."""
    biller_service, fee_rule = build_catalog(db)

    payment = Payment(
        reference=uuid4().hex,
        account_holder_id=holder.id,
        wallet_id=accounts.wallet_of(db, holder.id).id,
        biller_service_id=biller_service.id,
        input_fields={"meterNumber": "123"},
        amount=amount,
        service_fee=fee,
        total=amount + fee,
        fee_rule_id=fee_rule.id,
        fee_snapshot={"fee_type": "FIXED", "fixed_amount": str(fee)},
        status=status,
    )

    db.add(payment)
    db.flush()

    return payment


@pytest.fixture
def make_payment(db: Session):
    """make_payment(holder, status="INITIATED", amount=..., fee=...) in the test's session."""

    def make(
        holder: AccountHolder,
        status: str = "INITIATED",
        *,
        amount: Decimal = AMOUNT,
        fee: Decimal = FEE,
    ) -> Payment:
        return build_payment(db, holder, status, amount=amount, fee=fee)

    return make


@pytest.fixture
def payment(make_payment, sara: AccountHolder) -> Payment:
    """Sara's payment, as it looks while the biller is processing it."""
    return make_payment(sara, status="SENT_TO_BILLER")


@pytest.fixture
def make_inquiry(db: Session):
    """make_inquiry(holder, expires_in=...): a bill preview of 350.00 + 2.50 = 352.50."""

    def make(
        holder: AccountHolder,
        *,
        amount: Decimal = AMOUNT,
        fee: Decimal = FEE,
        expires_in: timedelta = timedelta(minutes=5),
    ) -> Inquiry:
        biller_service, fee_rule = build_catalog(db)
        inquiry = Inquiry(
            account_holder_id=holder.id,
            biller_service_id=biller_service.id,
            input_fields={"meterNumber": "123"},
            amount_due=amount,
            service_fee=fee,
            total=amount + fee,
            fee_rule_id=fee_rule.id,
            fee_snapshot={"fee_type": "FIXED", "fixed_amount": str(fee)},
            expires_at=datetime.now(UTC) + expires_in,
        )

        db.add(inquiry)
        db.flush()

        return inquiry

    return make
