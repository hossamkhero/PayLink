"""Integration tests for FR-26 raw CSV settlement file upload."""

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from paylink.catalog.models import BillerService


def test_upload_csv_settlement_file_matches_and_flags_discrepancy(
    db: Session, admin_client, sara, make_payment
) -> None:
    paid = make_payment(sara, status="COMPLETED")
    paid.biller_reference = "EC-CSV-OK"
    failed = make_payment(sara, status="FAILED")
    failed.biller_reference = "EC-CSV-FAIL"
    db.flush()

    # Put both payments under the same biller so one CSV reconciles both.
    svc_paid = db.get(BillerService, paid.biller_service_id)
    assert svc_paid is not None
    failed.biller_service_id = svc_paid.id
    db.flush()

    csv_body = (
        "biller_reference,amount,settlement_status\n"
        "EC-CSV-OK,350.00,RECEIVED\n"
        "EC-CSV-FAIL,350.00,RECEIVED\n"
        "EC-CSV-ORPHAN,120.00,RECEIVED\n"
    )
    today = datetime.now(UTC).date().isoformat()
    resp = admin_client.post(
        f"/admin/reconciliation/runs/csv?biller_id={svc_paid.biller_id}&settlement_date={today}&file_name=ec.csv",
        content=csv_body,
        headers={"Content-Type": "text/csv"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "COMPLETED"
    assert body["file_name"] == "ec.csv"
    assert len(body["rows"]) == 3
    types = sorted(d["discrepancy_type"] for d in body["discrepancies"])
    assert types == ["ORPHAN_SETTLEMENT", "STATUS_MISMATCH"]


def test_upload_csv_rejects_missing_headers(admin_client, make_biller) -> None:
    biller = make_biller("ElectroCo")
    today = datetime.now(UTC).date().isoformat()
    resp = admin_client.post(
        f"/admin/reconciliation/runs/csv?biller_id={biller.id}&settlement_date={today}",
        content="wrong_col,other\n1,2\n",
        headers={"Content-Type": "text/csv"},
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "INVALID_SETTLEMENT_CSV"
