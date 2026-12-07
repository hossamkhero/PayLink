"""A payment with its biller service, fee rule and wallet: the row every payments test needs."""

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.accounts.models import AccountHolder
from paylink.catalog.models import Biller, BillerService
from paylink.fees.models import FeeRule
from paylink.payments.models import Payment

AMOUNT = Decimal("350.00")
FEE = Decimal("2.50")
TOTAL = Decimal("352.50")


def build_payment(db: Session, holder: AccountHolder, status: str = "INITIATED") -> Payment:
    """A payment with the catalog rows it needs; status is set directly, the life cycle is opt-in."""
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

    payment = Payment(
        reference=uuid4().hex,
        account_holder_id=holder.id,
        wallet_id=accounts.wallet_of(db, holder.id).id,
        biller_service_id=biller_service.id,
        input_fields={"meterNumber": "123"},
        amount=AMOUNT,
        service_fee=FEE,
        total=TOTAL,
        fee_rule_id=fee_rule.id,
        fee_snapshot={"fee_type": "FIXED", "fixed_amount": str(FEE)},
        status=status,
    )

    db.add(payment)
    db.flush()

    return payment


@pytest.fixture
def make_payment(db: Session):
    """make_payment(holder, status="INITIATED") in the test's rolled-back session."""

    def make(holder: AccountHolder, status: str = "INITIATED") -> Payment:
        return build_payment(db, holder, status)

    return make


@pytest.fixture
def payment(make_payment, sara: AccountHolder) -> Payment:
    """Sara's payment, as it looks while the biller is processing it."""
    return make_payment(sara, status="SENT_TO_BILLER")
