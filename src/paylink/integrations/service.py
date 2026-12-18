"""Integration boundary: construct adapters, make calls, and durably log outcomes."""

import json
from collections.abc import Callable
from time import monotonic
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paylink.catalog import service as catalog
from paylink.catalog.models import Biller, BillerService
from paylink.integrations.base import (
    BillerAccepted,
    BillerAdapter,
    BillerError,
    BillerPending,
    BillerRefused,
    BillerResult,
    BillerTimedOut,
    PayRequest,
)
from paylink.integrations.models import BillerCallbackLog, BillerCallLog
from paylink.integrations.registry import build_adapter
from paylink.payments.models import Payment

DEDUPE_INDEX = "uq_biller_callback_log_applied_dedupe_key"


def adapter_for(db: Session, biller_id: UUID) -> tuple[Biller, BillerAdapter]:
    """Load a biller row through catalog and build its adapter."""
    biller = catalog.get_biller(db, biller_id)

    return biller, build_adapter(biller.adapter_key, biller.config, biller.timeout_seconds)


def inquire(
    db: Session,
    biller: Biller,
    input_fields: dict[str, str],
    *,
    inquiry_id: UUID | None = None,
    adapter: BillerAdapter | None = None,
) -> BillerResult:
    """Build the biller's adapter (unless supplied), run an inquiry, and write BillerCallLog."""
    result, _ = inquire_with_log(db, biller, input_fields, inquiry_id=inquiry_id, adapter=adapter)

    return result


def inquire_with_log(
    db: Session,
    biller: Biller,
    input_fields: dict[str, str],
    *,
    inquiry_id: UUID | None = None,
    adapter: BillerAdapter | None = None,
) -> tuple[BillerResult, UUID]:
    """Run an inquiry and return both the typed result and the BillerCallLog id."""
    resolved = adapter or build_adapter(biller.adapter_key, biller.config, biller.timeout_seconds)

    return _call_logged(
        db,
        biller,
        "INQUIRY",
        {"input_fields": input_fields},
        lambda: resolved.inquire(input_fields),
        inquiry_id=inquiry_id,
    )


def attach_inquiry(db: Session, call_log_id: UUID, inquiry_id: UUID) -> None:
    """Link an already-recorded inquiry call log to the inquiry row created from it."""
    row = db.get(BillerCallLog, call_log_id)

    if row is not None and row.inquiry_id is None:
        row.inquiry_id = inquiry_id
        db.flush()


def pay(
    db: Session,
    biller: Biller,
    request: PayRequest,
    *,
    payment_id: UUID | None = None,
    adapter: BillerAdapter | None = None,
) -> BillerResult:
    """Build the biller's adapter (unless supplied), send a payment, and write BillerCallLog."""
    resolved = adapter or build_adapter(biller.adapter_key, biller.config, biller.timeout_seconds)
    payload = {
        "reference": request.reference,
        "amount": str(request.amount),
        "input_fields": request.input_fields,
        "callback_url": request.callback_url,
    }

    return _call(
        db,
        biller,
        "PAYMENT",
        payload,
        lambda: resolved.pay(request),
        payment_id=payment_id,
    )


def check_status(
    db: Session,
    biller: Biller,
    reference: str,
    *,
    payment_id: UUID | None = None,
    adapter: BillerAdapter | None = None,
) -> BillerResult:
    """Build the biller's adapter (unless supplied), re-query status, and write BillerCallLog."""
    resolved = adapter or build_adapter(biller.adapter_key, biller.config, biller.timeout_seconds)

    return _call(
        db,
        biller,
        "STATUS",
        {"reference": reference},
        lambda: resolved.check_status(reference),
        payment_id=payment_id,
    )


def _call(
    db: Session,
    biller: Biller,
    operation: str,
    request_payload: dict[str, Any],
    call: Callable[[], BillerResult],
    *,
    payment_id: UUID | None = None,
    inquiry_id: UUID | None = None,
) -> BillerResult:
    result, _ = _call_logged(
        db,
        biller,
        operation,
        request_payload,
        call,
        payment_id=payment_id,
        inquiry_id=inquiry_id,
    )

    return result


def _call_logged(
    db: Session,
    biller: Biller,
    operation: str,
    request_payload: dict[str, Any],
    call: Callable[[], BillerResult],
    *,
    payment_id: UUID | None = None,
    inquiry_id: UUID | None = None,
) -> tuple[BillerResult, UUID]:
    started = monotonic()

    try:
        result = call()
    except Exception as error:
        result = BillerError(raw_code="ADAPTER_ERROR", message=str(error))

    duration = round((monotonic() - started) * 1000)

    if isinstance(result, BillerAccepted):
        outcome = "ACCEPTED"
    elif isinstance(result, BillerPending):
        outcome = "PENDING"
    elif isinstance(result, BillerRefused):
        outcome = "REFUSED"
    elif isinstance(result, BillerTimedOut):
        outcome = "TIMED_OUT"
    else:
        outcome = "ERROR"

    http_status = result.details.get("http_status")

    log = BillerCallLog(
        biller_id=biller.id,
        payment_id=payment_id,
        inquiry_id=inquiry_id,
        operation=operation,
        request_body=json.dumps(request_payload, default=str),
        response_body=json.dumps(
            {
                "biller_reference": result.biller_reference,
                "raw_code": result.raw_code,
                "details": result.details,
                "outcome": outcome,
            },
            default=str,
        ),
        outcome=outcome,
        http_status=http_status if isinstance(http_status, int) else None,
        duration_ms=duration,
    )

    db.add(log)
    db.flush()

    return result, log.id


def resolve_callback_biller(db: Session, adapter_key: str, reference: str) -> Biller | None:
    """Find the biller for an inbound callback, preferring the payment's own biller row."""
    biller = db.scalar(
        select(Biller)
        .join(BillerService, BillerService.biller_id == Biller.id)
        .join(Payment, Payment.biller_service_id == BillerService.id)
        .where(Payment.reference == reference, Biller.adapter_key == adapter_key)
    )

    if biller is not None:
        return biller

    return db.scalar(select(Biller).where(Biller.adapter_key == adapter_key).order_by(Biller.code))


def _find_payment_for_callback(
    db: Session, biller_id: UUID, reference: str, biller_reference: str | None
) -> Payment | None:
    payment = db.scalar(
        select(Payment)
        .join(BillerService, BillerService.id == Payment.biller_service_id)
        .where(Payment.reference == reference, BillerService.biller_id == biller_id)
    )

    if payment is not None or not biller_reference:
        return payment

    return db.scalar(
        select(Payment)
        .join(BillerService, BillerService.id == Payment.biller_service_id)
        .where(Payment.biller_reference == biller_reference, BillerService.biller_id == biller_id)
    )


def _is_dedupe_conflict(error: IntegrityError) -> bool:
    diag = getattr(error.orig, "diag", None)
    constraint = getattr(diag, "constraint_name", None)

    return constraint == DEDUPE_INDEX or DEDUPE_INDEX in str(error)


def record_callback(
    db: Session,
    biller: Biller,
    *,
    reference: str,
    status: str,
    biller_reference: str | None,
    event_id: str | None,
    payload: dict[str, Any],
) -> tuple[BillerCallbackLog, bool]:
    """Persist every callback; claim its dedupe key once for known payments (HC6).

    Returns (log_row, claimed). Unknown references are logged with IGNORED_UNKNOWN_REFERENCE and
    never claimed; duplicate events are logged with IGNORED_DUPLICATE.
    """
    dedupe_key = event_id or f"{reference}:{status.upper()}:{biller_reference or ''}"
    payment = _find_payment_for_callback(db, biller.id, reference, biller_reference)

    if payment is None:
        row = BillerCallbackLog(
            biller_id=biller.id,
            payment_id=None,
            biller_reference=biller_reference or reference,
            external_event_id=event_id,
            callback_status=status.upper(),
            dedupe_key=dedupe_key,
            payload=payload,
            processing_result="IGNORED_UNKNOWN_REFERENCE",
        )

        db.add(row)
        db.flush()

        return row, False

    row = BillerCallbackLog(
        biller_id=biller.id,
        payment_id=payment.id,
        biller_reference=biller_reference or reference,
        external_event_id=event_id,
        callback_status=status.upper(),
        dedupe_key=dedupe_key,
        payload=payload,
        processing_result="APPLIED",
    )

    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError as error:
        if not _is_dedupe_conflict(error):
            raise

        duplicate = BillerCallbackLog(
            biller_id=biller.id,
            payment_id=payment.id,
            biller_reference=biller_reference or reference,
            external_event_id=event_id,
            callback_status=status.upper(),
            dedupe_key=dedupe_key,
            payload=payload,
            processing_result="IGNORED_DUPLICATE",
        )

        db.add(duplicate)
        db.flush()

        return duplicate, False

    return row, True
