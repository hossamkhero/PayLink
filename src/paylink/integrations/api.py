"""Integration endpoints: biller callbacks."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from paylink.integrations import service
from paylink.integrations.models import BillerCallbackLog
from paylink.payments import service as payments
from paylink.payments.models import Payment
from paylink.shared.auth import require_role
from paylink.shared.db import DB

router = APIRouter(tags=["integrations"])

TRACE_ROLES = ("SUPPORT", "ADMIN", "FINANCE")


class TopUpNetCallback(BaseModel):
    model_config = ConfigDict(extra="allow")

    reference: str = Field(min_length=1)
    status: str = Field(min_length=1)
    biller_reference: str | None = None
    eventId: str | None = None


class CallbackView(BaseModel):
    accepted: bool
    duplicate: bool
    processing_result: str
    callback_log_id: str


@router.post("/callbacks/topupnet", response_model=CallbackView)
def topupnet_callback(body: TopUpNetCallback, db: DB) -> CallbackView:
    biller = service.resolve_callback_biller(db, "topupnet", body.reference)

    if biller is None:
        raise HTTPException(status_code=503, detail="TopUpNet is not configured.")

    row, claimed = service.record_callback(
        db,
        biller,
        reference=body.reference,
        status=body.status,
        biller_reference=body.biller_reference,
        event_id=body.eventId,
        payload=body.model_dump(),
    )

    if claimed:
        outcome = payments.apply_callback(db, row)

        if outcome.payment is not None and row.payment_id is None:
            row.payment_id = outcome.payment.id

        row.processing_result = outcome.note
        db.flush()

    return CallbackView(
        accepted=True,
        duplicate=row.processing_result == "IGNORED_DUPLICATE",
        processing_result=row.processing_result,
        callback_log_id=str(row.id),
    )


@router.get(
    "/callbacks/topupnet/{reference}",
    dependencies=[Depends(require_role(*TRACE_ROLES))],
)
def callback_history(reference: str, db: DB) -> list[dict[str, Any]]:
    payment = db.scalar(select(Payment).where(Payment.reference == reference))

    if payment is None:
        return []

    rows = db.scalars(
        select(BillerCallbackLog)
        .where(BillerCallbackLog.payment_id == payment.id)
        .order_by(BillerCallbackLog.received_at)
    ).all()

    return [
        {
            "id": str(row.id),
            "status": row.callback_status,
            "result": row.processing_result,
            "event_id": row.external_event_id,
            "received_at": row.received_at,
        }
        for row in rows
    ]
