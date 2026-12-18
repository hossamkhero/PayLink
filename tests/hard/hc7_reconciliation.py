"""HC7 / US-25 AC2: settlement file lists a payment PayLink has as Failed -> OPEN discrepancy."""

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from paylink.catalog.models import BillerService
from paylink.reconciliation import service as recon


def test_failed_payment_in_settlement_file_opens_discrepancy(
    db: Session, sara, make_payment
) -> None:
    payment = make_payment(sara, status="FAILED")
    payment.biller_reference = "EC-FAIL-77"
    db.flush()

    biller_id = db.get(BillerService, payment.biller_service_id).biller_id
    report = recon.run_reconciliation(
        db,
        biller_id,
        datetime.now(UTC).date(),
        "electroco-hc7.csv",
        [recon.SettlementInput("EC-FAIL-77", Decimal("350.00"), "Received")],
    )

    assert len(report.discrepancies) == 1

    discrepancy = report.discrepancies[0]

    assert discrepancy.discrepancy_type == "STATUS_MISMATCH"
    assert discrepancy.expected == "Failed"
    assert discrepancy.actual == "Received"
    assert discrepancy.status == "OPEN"
    assert discrepancy.payment_id == payment.id
