"""Integration endpoints: biller callbacks."""

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from paylink.catalog.models import Biller
from paylink.integrations import service
from paylink.integrations.models import BillerCallbackLog
from paylink.shared.db import DB

router = APIRouter(tags=["integrations"])


class TopUpNetCallback(BaseModel):
    model_config = ConfigDict(extra="allow")

    reference: str = Field(min_length=1)
    status: str = Field(pattern="^(success|failed)$")
    biller_reference: str | None = None
    eventId: str | None = None


class CallbackView(BaseModel):
    accepted: bool
    duplicate: bool
    callback_log_id: str


@router.post("/callbacks/topupnet", response_model=CallbackView)
def topupnet_callback(body: TopUpNetCallback, db: DB) -> CallbackView:
    biller = db.scalar(select(Biller).where(Biller.adapter_key == "topupnet"))
    if biller is None:
        raise HTTPException(status_code=503, detail="TopUpNet is not configured.")
    row, applied = service.record_callback(
        db,
        biller,
        reference=body.reference,
        status=body.status,
        biller_reference=body.biller_reference,
        event_id=body.eventId,
        payload=body.model_dump(),
    )
    return CallbackView(
        accepted=True,
        duplicate=not applied,
        callback_log_id=str(row.id),
    )


@router.get("/callbacks/topupnet/{reference}")
def callback_history(reference: str, db: DB) -> list[dict[str, Any]]:
    from paylink.payments.models import Payment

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
