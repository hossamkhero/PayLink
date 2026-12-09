"""Endpoints: reading a payment and its state history (US-21, FR-20)."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header
from pydantic import BaseModel, ConfigDict

from paylink.payments import service
from paylink.payments.models import Payment
from paylink.shared.auth import CurrentUser, CurrentUserDep
from paylink.shared.db import DB
from paylink.shared.errors import NotFound

router = APIRouter(tags=["payments"])

# Staff who may read any payment. A customer may read only their own.
READERS = {"SUPPORT", "ADMIN", "FINANCE"}


class PaymentView(BaseModel):
    """What a caller sees of a payment. Amounts are strings in JSON, like the ledger."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    reference: str
    status: str
    account_holder_id: UUID
    biller_service_id: UUID
    inquiry_id: UUID | None
    amount: Decimal
    service_fee: Decimal
    total: Decimal
    biller_reference: str | None
    rejection_reason: str | None
    failure_reason: str | None
    created_at: datetime
    updated_at: datetime


class TransitionView(BaseModel):
    """One applied transition of the life cycle."""

    model_config = ConfigDict(from_attributes=True)

    from_state: str | None
    to_state: str
    event: str
    sequence: int
    created_at: datetime


class SubmitRequest(BaseModel):
    """Confirm an inquiry. The Idempotency-Key header is what makes a retry safe."""

    inquiry_id: UUID


def visible(payment: Payment, user: CurrentUser) -> Payment:
    """The payment if this caller may read it.

    Someone else's payment is reported as not found, not forbidden: a reference must not tell a
    caller that another customer's payment exists (US-21).
    """
    if payment.account_holder_id == user.id:
        return payment

    if user.kind == "STAFF" and user.role in READERS:
        return payment

    raise NotFound("No payment has that reference.", code="PAYMENT_NOT_FOUND")


@router.post("/payments", status_code=201)
def confirm_payment(
    body: SubmitRequest,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1)],
    user: CurrentUserDep,
    db: DB,
) -> PaymentView:
    """Pay an inquiry from the wallet: hold the total, then answer with the payment.

    A retry with the same key returns the first payment and its current status; it never holds the
    money twice (US-10, US-11, HC1).
    """
    inquiry = service.inquiry_for(db, body.inquiry_id, user.id)
    payment = service.pay(db, inquiry, idempotency_key, user.actor)

    return PaymentView.model_validate(payment)


@router.get("/payments/{reference}")
def read_payment(reference: str, user: CurrentUserDep, db: DB) -> PaymentView:
    payment = visible(service.by_reference(db, reference), user)

    return PaymentView.model_validate(payment)


@router.get("/payments/{reference}/history")
def read_history(reference: str, user: CurrentUserDep, db: DB) -> list[TransitionView]:
    payment = visible(service.by_reference(db, reference), user)

    return [TransitionView.model_validate(row) for row in service.history(db, payment.id)]
