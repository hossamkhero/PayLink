"""FR-26 / US-25: matching settlement files, detecting amount/missing/orphan discrepancies."""

from datetime import UTC, datetime
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.catalog.models import BillerService
from paylink.reconciliation import service as recon
from paylink.shared.models import AuditLog


def _biller_of(db: Session, payment):
    return db.get(BillerService, payment.biller_service_id).biller_id


def test_matching_settlement_row_produces_no_discrepancies(db: Session, sara, make_payment) -> None:
    payment = make_payment(sara, status="COMPLETED")
    payment.biller_reference = "EC-MATCH-1"
    db.flush()

    today = datetime.now(UTC).date()
    report = recon.run_reconciliation(
        db,
        _biller_of(db, payment),
        today,
        "electroco-2026-12-18.csv",
        [recon.SettlementInput("EC-MATCH-1", Decimal("350.00"), "RECEIVED")],
    )

    assert report.run.status == "COMPLETED"
    assert report.discrepancies == []
    assert [r.match_result for r in report.rows] == ["MATCHED"]


def test_amount_mismatch_and_orphan_and_missing_settlement(db: Session, sara, make_payment) -> None:
    payment = make_payment(sara, status="COMPLETED")
    payment.biller_reference = "EC-AMT-1"
    db.flush()
    biller_id = _biller_of(db, payment)

    # A second completed payment on the same biller that is missing from the file.
    missing = make_payment(sara, status="COMPLETED")
    missing.biller_service_id = payment.biller_service_id
    missing.biller_reference = "EC-MISSING-1"
    db.flush()

    today = datetime.now(UTC).date()
    report = recon.run_reconciliation(
        db,
        biller_id,
        today,
        "electroco.csv",
        [
            recon.SettlementInput("EC-AMT-1", Decimal("340.00"), "RECEIVED"),
            recon.SettlementInput("EC-ORPHAN-9", Decimal("99.00"), "RECEIVED"),
        ],
    )

    by_type = {d.discrepancy_type: d for d in report.discrepancies}

    assert set(by_type) == {"AMOUNT_MISMATCH", "ORPHAN_SETTLEMENT", "MISSING_SETTLEMENT"}
    assert by_type["AMOUNT_MISMATCH"].expected == "350.00"
    assert by_type["AMOUNT_MISMATCH"].actual == "340.00"


def test_finance_can_run_and_resolve_discrepancy_over_http(
    db: Session, sara, make_payment, make_staff, login_as, sara_client: TestClient
) -> None:
    payment = make_payment(sara, status="COMPLETED")
    biller_id = _biller_of(db, payment)
    finance = make_staff("fin@paylink.test", role="FINANCE")
    client = login_as(finance.email)
    today = datetime.now(UTC).date().isoformat()

    payload = {
        "biller_id": str(biller_id),
        "settlement_date": today,
        "file_name": "file.csv",
        "rows": [{"biller_reference": "ORPHAN-1", "amount": "10.00"}],
    }

    assert sara_client.post("/admin/reconciliation/runs", json=payload).status_code == 403

    created = client.post("/admin/reconciliation/runs", json=payload)
    assert created.status_code == 201, created.text

    run_id = created.json()["id"]
    fetched = client.get(f"/admin/reconciliation/runs/{run_id}")
    assert fetched.status_code == 200

    disc_id = created.json()["discrepancies"][0]["id"]
    resolved = client.post(f"/admin/reconciliation/discrepancies/{disc_id}/resolve")
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "RESOLVED"

    audit = db.scalar(select(AuditLog).where(AuditLog.action == "DISCREPANCY_RESOLVED"))
    assert audit is not None
