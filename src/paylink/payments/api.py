"""Endpoints: starting a bill inquiry, then reading and paying it (US-09, US-10, US-21)."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict, Field

from paylink.accounts import service as accounts
from paylink.payments import service, states
from paylink.payments.models import Payment
from paylink.shared.auth import CurrentUser, CurrentUserDep, require_role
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
    initiated_by_agent_id: UUID | None = None
    commission_amount: Decimal | None = None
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


class AgentInquiryRequest(BaseModel):
    """An agent starts a bill inquiry on behalf of a customer (FR-17)."""

    customer_phone: str = Field(min_length=4)
    biller_service_id: UUID
    input_fields: dict[str, str]


class AgentSubmitRequest(BaseModel):
    """An agent confirms an inquiry on behalf of a customer (FR-17)."""

    customer_phone: str = Field(min_length=4)
    inquiry_id: UUID


class BillerCallView(BaseModel):
    """One attempt to talk to a biller, with the raw bodies support needs (US-21)."""

    model_config = ConfigDict(from_attributes=True)

    operation: str
    outcome: str
    http_status: int | None
    duration_ms: int | None
    request_body: str
    response_body: str | None
    created_at: datetime


class BillerCallbackView(BaseModel):
    """One callback from a biller; duplicates stay in the log with their processing result."""

    model_config = ConfigDict(from_attributes=True)

    biller_reference: str
    external_event_id: str | None
    callback_status: str
    dedupe_key: str
    payload: dict[str, Any]
    processing_result: str
    received_at: datetime


class NotificationView(BaseModel):
    """One SMS or push message and where its delivery got to."""

    model_config = ConfigDict(from_attributes=True)

    channel: str
    message: str
    status: str
    attempts: int
    last_error: str | None
    next_attempt_at: datetime | None
    sent_at: datetime | None
    created_at: datetime


class PaymentTraceView(BaseModel):
    """The support search result: the payment and every log around it (US-21, FR-20)."""

    payment: PaymentView
    state_history: list[TransitionView]
    biller_calls: list[BillerCallView]
    biller_callbacks: list[BillerCallbackView]
    notifications: list[NotificationView]


class InquiryRequest(BaseModel):
    """Start a bill inquiry: which service, and what the biller needs to find the bill."""

    biller_service_id: UUID
    input_fields: dict[str, str] = {}


class InquiryView(BaseModel):
    """The quote the customer confirms against, with the moment it goes stale (US-09)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    amount_due: Decimal
    service_fee: Decimal
    total: Decimal
    expires_at: datetime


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


@router.post("/inquiries", status_code=201)
def start_inquiry(body: InquiryRequest, user: CurrentUserDep, db: DB) -> InquiryView:
    """Ask the biller what is owed and freeze the fee and total (US-09, FR-8).

    The body carries no amount: the biller's bill and the fee rule decide both, and the payment
    later copies them, so nobody can name their own price (A-4).
    """
    inquiry = service.create_inquiry(db, user.id, body.biller_service_id, body.input_fields)

    return InquiryView.model_validate(inquiry)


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

    if payment.status == states.PaymentStatus.FUNDS_HELD.value:
        payment = service.send(db, payment)

    return PaymentView.model_validate(payment)


@router.post("/agent/inquiries", status_code=201)
def agent_start_inquiry(
    body: AgentInquiryRequest,
    _user: Annotated[CurrentUser, Depends(require_role("AGENT"))],
    db: DB,
) -> InquiryView:
    """Start a bill inquiry for a customer at an agent terminal (FR-17, US-18)."""
    customer = accounts.customer_by_phone(db, body.customer_phone)
    inquiry = service.create_inquiry(db, customer.id, body.biller_service_id, body.input_fields)

    return InquiryView.model_validate(inquiry)


@router.post("/agent/payments", status_code=201)
def agent_confirm_payment(
    body: AgentSubmitRequest,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1)],
    user: Annotated[CurrentUser, Depends(require_role("AGENT"))],
    db: DB,
) -> PaymentView:
    """Pay a customer's inquiry on their behalf and record the agent for commission (FR-17)."""
    customer = accounts.customer_by_phone(db, body.customer_phone)
    inquiry = service.inquiry_for(db, body.inquiry_id, customer.id)
    payment = service.pay(db, inquiry, idempotency_key, user.actor, initiated_by_agent_id=user.id)

    if payment.status == states.PaymentStatus.FUNDS_HELD.value:
        payment = service.send(db, payment)

    return PaymentView.model_validate(payment)


@router.get("/payments/{reference}")
def read_payment(reference: str, user: CurrentUserDep, db: DB) -> PaymentView:
    payment = visible(service.by_reference(db, reference), user)

    return PaymentView.model_validate(payment)


@router.get("/payments/{reference}/history")
def read_history(reference: str, user: CurrentUserDep, db: DB) -> list[TransitionView]:
    payment = visible(service.by_reference(db, reference), user)

    return [TransitionView.model_validate(row) for row in service.history(db, payment.id)]


@router.get("/payments/{reference}/trace")
def read_trace(
    reference: str,
    _user: Annotated[CurrentUser, Depends(require_role("SUPPORT", "ADMIN", "FINANCE"))],
    db: DB,
) -> PaymentTraceView:
    """Support searches by reference and gets the payment plus every log (US-21).

    Customers already see their own payment and history; raw biller bodies are staff-only.
    """
    trace = service.trace(db, reference)

    return PaymentTraceView(
        payment=PaymentView.model_validate(trace.payment),
        state_history=[TransitionView.model_validate(row) for row in trace.state_history],
        biller_calls=[BillerCallView.model_validate(row) for row in trace.biller_calls],
        biller_callbacks=[BillerCallbackView.model_validate(row) for row in trace.biller_callbacks],
        notifications=[NotificationView.model_validate(row) for row in trace.notifications],
    )


@router.post("/admin/payments/retry-unknown")
def retry_unknown_payments(
    _user: Annotated[CurrentUser, Depends(require_role("ADMIN", "SUPPORT", "FINANCE"))],
    db: DB,
) -> list[PaymentView]:
    """Trigger the due retry pass for UNKNOWN payments (FR-13, BR-10)."""
    return [PaymentView.model_validate(row) for row in service.retry_due_unknown(db)]
