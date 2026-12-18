"""Nightly reconciliation: match biller settlement files against PayLink payments (FR-26)."""

import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paylink.catalog import service as catalog
from paylink.catalog.models import BillerService
from paylink.payments.models import Payment
from paylink.reconciliation.models import Discrepancy, ReconciliationRun, SettlementRow
from paylink.shared import events
from paylink.shared.audit import Actor, record_admin
from paylink.shared.errors import NotFound, Unprocessable
from paylink.shared.money import money

RECEIVED_STATUSES = {"RECEIVED", "PAID", "SETTLED", "COMPLETED", "SUCCESS"}


@dataclass(frozen=True)
class SettlementInput:
    """One row parsed from a biller's settlement file."""

    biller_reference: str
    amount: Decimal
    settlement_status: str = "RECEIVED"


def parse_settlement_csv(csv_text: str) -> list[SettlementInput]:
    """Parse a CSV settlement file with columns biller_reference, amount, settlement_status."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    fieldnames = {name.strip() for name in (reader.fieldnames or []) if name}

    if not {"biller_reference", "amount"}.issubset(fieldnames):
        raise Unprocessable(
            "Settlement CSV must include biller_reference and amount headers.",
            code="INVALID_SETTLEMENT_CSV",
        )

    entries: list[SettlementInput] = []

    for line_no, raw in enumerate(reader, start=2):
        ref = (raw.get("biller_reference") or "").strip()
        raw_amount = (raw.get("amount") or "").strip()
        status = (raw.get("settlement_status") or "RECEIVED").strip() or "RECEIVED"

        if not ref or not raw_amount:
            raise Unprocessable(
                f"Row {line_no} is missing biller_reference or amount.",
                code="INVALID_SETTLEMENT_CSV",
            )

        try:
            amount = Decimal(raw_amount)
        except InvalidOperation as error:
            raise Unprocessable(
                f"Row {line_no} has an invalid amount: {raw_amount!r}.",
                code="INVALID_SETTLEMENT_CSV",
            ) from error

        entries.append(
            SettlementInput(biller_reference=ref, amount=amount, settlement_status=status)
        )

    return entries


@dataclass(frozen=True)
class ReconciliationReport:
    """A reconciliation run together with its matched rows and discrepancies."""

    run: ReconciliationRun
    rows: Sequence[SettlementRow]
    discrepancies: Sequence[Discrepancy]


def run_reconciliation(
    db: Session,
    biller_id: UUID,
    settlement_date: date,
    file_name: str,
    entries: Sequence[SettlementInput],
) -> ReconciliationReport:
    """Compare one biller's settlement rows against PayLink's payments (US-25, HC7)."""
    biller = catalog.get_biller(db, biller_id)
    run = ReconciliationRun(
        biller_id=biller.id,
        settlement_date=settlement_date,
        file_name=file_name,
        status="RUNNING",
    )

    db.add(run)
    db.flush()

    return _execute_run(db, run, entries)


def request_reconciliation(
    db: Session,
    biller_id: UUID,
    settlement_date: date,
    file_name: str,
    entries: Sequence[SettlementInput],
) -> ReconciliationRun:
    """Create a PENDING run and publish a reconciliation.requested event for the worker."""
    biller = catalog.get_biller(db, biller_id)
    run = ReconciliationRun(
        biller_id=biller.id,
        settlement_date=settlement_date,
        file_name=file_name,
        status="PENDING",
    )

    db.add(run)
    db.flush()
    events.publish(
        db,
        events.RECONCILIATION_REQUESTED,
        {
            "run_id": str(run.id),
            "biller_id": str(biller.id),
            "settlement_date": settlement_date.isoformat(),
            "file_name": file_name,
            "rows": [
                {
                    "biller_reference": entry.biller_reference,
                    "amount": str(money(entry.amount)),
                    "settlement_status": entry.settlement_status,
                }
                for entry in entries
            ],
        },
    )

    return run


def handle_reconciliation_requested(db: Session, event: events.DomainEvent) -> None:
    """Execute a queued reconciliation run idempotently when reconciliation.requested arrives."""
    if event.event_type != events.RECONCILIATION_REQUESTED:
        return

    run_id = UUID(str(event.payload["run_id"]))
    run = db.get(ReconciliationRun, run_id)

    # Ignore unknown runs or duplicate deliveries for runs that already completed.
    if run is None or run.status == "COMPLETED":
        return

    entries = [
        SettlementInput(
            biller_reference=str(item["biller_reference"]),
            amount=Decimal(str(item["amount"])),
            settlement_status=str(item.get("settlement_status", "RECEIVED")),
        )
        for item in event.payload.get("rows", [])
    ]
    run.status = "RUNNING"
    db.flush()
    _execute_run(db, run, entries)


def _execute_run(
    db: Session,
    run: ReconciliationRun,
    entries: Sequence[SettlementInput],
) -> ReconciliationReport:
    biller_id = run.biller_id
    settlement_date = run.settlement_date
    matched_payment_ids: set[UUID] = set()
    rows: list[SettlementRow] = []
    discrepancies: list[Discrepancy] = []

    for entry in entries:
        amount = money(entry.amount)
        settlement_status = entry.settlement_status.upper()
        payment = _find_payment(db, biller_id, entry.biller_reference)
        row = SettlementRow(
            run_id=run.id,
            biller_reference=entry.biller_reference,
            amount=amount,
            settlement_status=settlement_status,
            matched_payment_id=payment.id if payment else None,
        )

        db.add(row)
        db.flush()

        if payment is None:
            row.match_result = "ORPHAN_SETTLEMENT"
            discrepancy = Discrepancy(
                run_id=run.id,
                settlement_row_id=row.id,
                payment_id=None,
                discrepancy_type="ORPHAN_SETTLEMENT",
                expected=None,
                actual=entry.settlement_status,
                status="OPEN",
            )
            db.add(discrepancy)
            discrepancies.append(discrepancy)
        else:
            matched_payment_ids.add(payment.id)
            discrepancy = _compare_row(run.id, row, payment, amount, settlement_status)

            if discrepancy is not None:
                db.add(discrepancy)
                discrepancies.append(discrepancy)

        rows.append(row)

    # Check for completed PayLink payments on this date that the biller omitted from the file.
    missing_payments = db.scalars(
        select(Payment)
        .join(BillerService, BillerService.id == Payment.biller_service_id)
        .where(
            BillerService.biller_id == biller_id,
            Payment.status == "COMPLETED",
            func.date(Payment.created_at) == settlement_date,
        )
    ).all()

    for payment in missing_payments:
        if payment.id in matched_payment_ids:
            continue

        discrepancy = Discrepancy(
            run_id=run.id,
            settlement_row_id=None,
            payment_id=payment.id,
            discrepancy_type="MISSING_SETTLEMENT",
            expected="Received",
            actual="Missing",
            status="OPEN",
        )
        db.add(discrepancy)
        discrepancies.append(discrepancy)

    run.status = "COMPLETED"
    run.finished_at = datetime.now(UTC)
    db.flush()

    for discrepancy in discrepancies:
        events.publish(
            db,
            events.DISCREPANCY_FLAGGED,
            {
                "run_id": str(run.id),
                "discrepancy_id": str(discrepancy.id),
                "discrepancy_type": discrepancy.discrepancy_type,
                "payment_id": str(discrepancy.payment_id) if discrepancy.payment_id else None,
            },
        )

    events.publish(
        db,
        events.RECONCILIATION_COMPLETED,
        {
            "run_id": str(run.id),
            "biller_id": str(biller_id),
            "row_count": len(rows),
            "discrepancy_count": len(discrepancies),
        },
    )

    return ReconciliationReport(run=run, rows=rows, discrepancies=discrepancies)


def _find_payment(db: Session, biller_id: UUID, biller_reference: str) -> Payment | None:
    return db.scalars(
        select(Payment)
        .join(BillerService, BillerService.id == Payment.biller_service_id)
        .where(
            BillerService.biller_id == biller_id,
            Payment.biller_reference == biller_reference,
        )
    ).one_or_none()


def _compare_row(
    run_id: UUID,
    row: SettlementRow,
    payment: Payment,
    amount: Decimal,
    settlement_status: str,
) -> Discrepancy | None:
    is_received = settlement_status in RECEIVED_STATUSES

    if is_received and payment.status == "COMPLETED" and payment.amount == amount:
        row.match_result = "MATCHED"

        return None

    if is_received and payment.status in {"FAILED", "REFUNDED"}:
        row.match_result = "STATUS_MISMATCH"

        return Discrepancy(
            run_id=run_id,
            settlement_row_id=row.id,
            payment_id=payment.id,
            discrepancy_type="STATUS_MISMATCH",
            expected="Failed",
            actual="Received",
            status="OPEN",
        )

    if is_received and payment.status == "COMPLETED" and payment.amount != amount:
        row.match_result = "AMOUNT_MISMATCH"

        return Discrepancy(
            run_id=run_id,
            settlement_row_id=row.id,
            payment_id=payment.id,
            discrepancy_type="AMOUNT_MISMATCH",
            expected=f"{payment.amount:.2f}",
            actual=f"{amount:.2f}",
            status="OPEN",
        )

    row.match_result = "STATUS_MISMATCH"

    return Discrepancy(
        run_id=run_id,
        settlement_row_id=row.id,
        payment_id=payment.id,
        discrepancy_type="STATUS_MISMATCH",
        expected=payment.status,
        actual=settlement_status,
        status="OPEN",
    )


def get_report(db: Session, run_id: UUID) -> ReconciliationReport:
    run = db.get(ReconciliationRun, run_id)

    if run is None:
        raise NotFound("No reconciliation run has that id.", code="RECONCILIATION_NOT_FOUND")

    rows = db.scalars(select(SettlementRow).where(SettlementRow.run_id == run.id)).all()
    discrepancies = db.scalars(select(Discrepancy).where(Discrepancy.run_id == run.id)).all()

    return ReconciliationReport(run=run, rows=rows, discrepancies=discrepancies)


def resolve_discrepancy(db: Session, discrepancy_id: UUID, actor: Actor) -> Discrepancy:
    discrepancy = db.get(Discrepancy, discrepancy_id)

    if discrepancy is None:
        raise NotFound("No discrepancy has that id.", code="DISCREPANCY_NOT_FOUND")

    before = {"status": discrepancy.status}
    discrepancy.status = "RESOLVED"
    discrepancy.resolved_by = actor.id
    discrepancy.resolved_at = datetime.now(UTC)

    record_admin(
        db,
        actor,
        action="DISCREPANCY_RESOLVED",
        reason_code="RECONCILIATION_REVIEW",
        entity_type="discrepancy",
        entity_id=discrepancy.id,
        before=before,
        after={"status": "RESOLVED"},
    )
    db.flush()

    return discrepancy


def register_handlers() -> None:
    """Subscribe this module to asynchronous reconciliation requests."""
    events.subscribe(events.RECONCILIATION_REQUESTED, handle_reconciliation_requested)


register_handlers()
