"""Reconciliation endpoints (FINANCE / ADMIN / SUPPORT)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from paylink.reconciliation import service
from paylink.shared.auth import CurrentUser, require_role
from paylink.shared.db import DB

router = APIRouter(tags=["reconciliation"])


class SettlementRowIn(BaseModel):
    biller_reference: str = Field(min_length=1)
    amount: Decimal
    settlement_status: str = "RECEIVED"


class RunRequest(BaseModel):
    biller_id: UUID
    settlement_date: date
    file_name: str = Field(min_length=1)
    rows: list[SettlementRowIn]


class SettlementRowView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    biller_reference: str
    amount: Decimal
    settlement_status: str
    matched_payment_id: UUID | None
    match_result: str | None


class DiscrepancyView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    settlement_row_id: UUID | None
    payment_id: UUID | None
    discrepancy_type: str
    expected: str | None
    actual: str | None
    status: str
    resolved_by: UUID | None
    resolved_at: datetime | None


class ReconciliationReportView(BaseModel):
    id: UUID
    biller_id: UUID
    settlement_date: date
    file_name: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    rows: list[SettlementRowView]
    discrepancies: list[DiscrepancyView]


def _to_view(report: service.ReconciliationReport) -> ReconciliationReportView:
    return ReconciliationReportView(
        id=report.run.id,
        biller_id=report.run.biller_id,
        settlement_date=report.run.settlement_date,
        file_name=report.run.file_name,
        status=report.run.status,
        started_at=report.run.started_at,
        finished_at=report.run.finished_at,
        rows=[SettlementRowView.model_validate(r) for r in report.rows],
        discrepancies=[DiscrepancyView.model_validate(d) for d in report.discrepancies],
    )


@router.post("/admin/reconciliation/runs", status_code=201)
def create_run(
    body: RunRequest,
    _user: Annotated[CurrentUser, Depends(require_role("FINANCE", "ADMIN"))],
    db: DB,
) -> ReconciliationReportView:
    entries = [
        service.SettlementInput(
            biller_reference=row.biller_reference,
            amount=row.amount,
            settlement_status=row.settlement_status,
        )
        for row in body.rows
    ]
    report = service.run_reconciliation(
        db, body.biller_id, body.settlement_date, body.file_name, entries
    )

    return _to_view(report)


@router.post("/admin/reconciliation/runs/async", status_code=202)
def enqueue_run(
    body: RunRequest,
    _user: Annotated[CurrentUser, Depends(require_role("FINANCE", "ADMIN"))],
    db: DB,
) -> ReconciliationReportView:
    """Queue a reconciliation run onto the event bus for asynchronous worker execution."""
    entries = [
        service.SettlementInput(
            biller_reference=row.biller_reference,
            amount=row.amount,
            settlement_status=row.settlement_status,
        )
        for row in body.rows
    ]
    run = service.request_reconciliation(
        db, body.biller_id, body.settlement_date, body.file_name, entries
    )

    return _to_view(service.get_report(db, run.id))


@router.post("/admin/reconciliation/runs/csv", status_code=201)
async def upload_csv_run(
    biller_id: UUID,
    settlement_date: date,
    request: Request,
    _user: Annotated[CurrentUser, Depends(require_role("FINANCE", "ADMIN"))],
    db: DB,
    file_name: str = "settlement.csv",
) -> ReconciliationReportView:
    """Run reconciliation directly from a raw CSV settlement file body (FR-26)."""
    body = (await request.body()).decode("utf-8")
    entries = service.parse_settlement_csv(body)
    report = service.run_reconciliation(db, biller_id, settlement_date, file_name, entries)

    return _to_view(report)


@router.get("/admin/reconciliation/runs/{run_id}")
def read_run(
    run_id: UUID,
    _user: Annotated[CurrentUser, Depends(require_role("FINANCE", "ADMIN", "SUPPORT"))],
    db: DB,
) -> ReconciliationReportView:
    return _to_view(service.get_report(db, run_id))


@router.post("/admin/reconciliation/discrepancies/{discrepancy_id}/resolve")
def resolve_discrepancy(
    discrepancy_id: UUID,
    user: Annotated[CurrentUser, Depends(require_role("FINANCE", "ADMIN"))],
    db: DB,
) -> DiscrepancyView:
    row = service.resolve_discrepancy(db, discrepancy_id, user.actor)

    return DiscrepancyView.model_validate(row)
