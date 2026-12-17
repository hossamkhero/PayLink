"""Integration boundary: construct adapters, make calls, and durably log outcomes."""

import json
from time import monotonic
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paylink.catalog.models import Biller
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
from paylink.shared.errors import NotFound


def adapter_for(db: Session, biller_id: UUID) -> tuple[Biller, BillerAdapter]:
    biller = db.get(Biller, biller_id)
    if biller is None:
        raise NotFound("No biller has that id.", code="BILLER_NOT_FOUND")
    return biller, build_adapter(biller.adapter_key, biller.config, biller.timeout_seconds)


def inquire(
    db: Session,
    biller: Biller,
    adapter: BillerAdapter,
    input_fields: dict[str, str],
    *,
    inquiry_id: UUID | None = None,
) -> BillerResult:
    return _call(
        db,
        biller,
        "INQUIRY",
        lambda: adapter.inquire(input_fields),
        inquiry_id=inquiry_id,
    )


def pay(
    db: Session,
    biller: Biller,
    adapter: BillerAdapter,
    request: PayRequest,
    *,
    payment_id: UUID | None = None,
) -> BillerResult:
    return _call(
        db,
        biller,
        "PAYMENT",
        lambda: adapter.pay(request),
        payment_id=payment_id,
    )


def check_status(
    db: Session,
    biller: Biller,
    adapter: BillerAdapter,
    reference: str,
    *,
    payment_id: UUID | None = None,
) -> BillerResult:
    return _call(
        db,
        biller,
        "STATUS",
        lambda: adapter.check_status(reference),
        payment_id=payment_id,
    )


def _call(
    db: Session,
    biller: Biller,
    operation: str,
    call,
    *,
    payment_id: UUID | None = None,
    inquiry_id: UUID | None = None,
) -> BillerResult:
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

    db.add(
        BillerCallLog(
            biller_id=biller.id,
            payment_id=payment_id,
            inquiry_id=inquiry_id,
            operation=operation,
            request_body=json.dumps({"operation": operation}),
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
            http_status=None,
            duration_ms=duration,
        )
    )
    db.flush()
    return result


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
    """Persist every callback; an already-applied event is recorded as ignored (HC6)."""
    dedupe_key = event_id or f"{reference}:{status}:{biller_reference or ''}"
    payment = db.scalar(select(Payment).where(Payment.reference == reference))
    row = BillerCallbackLog(
        biller_id=biller.id,
        payment_id=payment.id if payment else None,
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
    except IntegrityError:
        row.processing_result = "IGNORED_DUPLICATE"
        db.add(row)
        db.flush()
        return row, False
    return row, True
