"""Accounts, wallet, verification, top-up and audit endpoints."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from paylink.accounts import service
from paylink.shared.auth import (
    CurrentUser,
    CurrentUserDep,
    end_session,
    require_role,
    start_session,
)
from paylink.shared.config import get_settings
from paylink.shared.db import DB

router = APIRouter(tags=["accounts"])


class LoginRequest(BaseModel):
    login: str  # phone for customers and agents, email for staff
    password: str


class RegisterRequest(BaseModel):
    name: str = Field(min_length=1)
    phone: str = Field(min_length=4)
    email: str | None = None
    password: str = Field(min_length=6)


class RegisteredView(BaseModel):
    id: UUID
    name: str
    phone: str
    email: str | None
    verification_level: str
    wallet_id: UUID
    available: Decimal
    held: Decimal


class LedgerEntryView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    entry_type: str
    available_delta: Decimal
    held_delta: Decimal
    reason_code: str
    payment_id: UUID | None
    topup_id: UUID | None
    created_at: datetime


class WalletView(BaseModel):
    id: UUID
    currency: str
    available: Decimal
    held: Decimal
    entries: list[LedgerEntryView]


class VerificationSubmitRequest(BaseModel):
    document_ref: str = Field(min_length=1)


class VerificationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    account_holder_id: UUID
    document_ref: str
    status: str
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    created_at: datetime


class CardTopUpRequest(BaseModel):
    amount: Decimal


class AgentTopUpRequest(BaseModel):
    customer_phone: str = Field(min_length=4)
    amount: Decimal


class TopUpView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    reference: str
    channel: str
    amount: Decimal
    status: str
    created_at: datetime


class BlockRequest(BaseModel):
    reason_code: str = Field(default="MANUAL_REVIEW", min_length=1)
    blocked_until: datetime | None = None


class BlockView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    account_holder_id: UUID
    reason_code: str
    blocked_from: datetime
    blocked_until: datetime | None
    created_by: UUID | None


class UnblockRequest(BaseModel):
    reason_code: str = Field(default="MANUAL_RELEASE", min_length=1)


class UnblockView(BaseModel):
    account_holder_id: UUID
    unblocked_count: int


class AuditLogView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    audit_type: str
    actor_id: UUID | None
    actor_type: str
    action: str
    reason_code: str
    correlation_id: UUID | None
    ledger_entry_id: UUID | None
    entity_type: str | None
    entity_id: UUID | None
    before_state: dict[str, Any] | None
    after_state: dict[str, Any] | None
    details: dict[str, Any] | None
    created_at: datetime


@router.post("/auth/register", status_code=201)
def register(body: RegisterRequest, db: DB) -> RegisteredView:
    customer, wallet = service.register_customer(
        db,
        name=body.name,
        phone=body.phone,
        email=body.email,
        password=body.password,
    )
    bal = service.balance(db, wallet.id)

    return RegisteredView(
        id=customer.id,
        name=customer.name,
        phone=customer.phone,
        email=customer.email,
        verification_level=customer.verification_level or "BASIC",
        wallet_id=wallet.id,
        available=bal.available,
        held=bal.held,
    )


@router.post("/auth/login")
def login(body: LoginRequest, response: Response, db: DB) -> CurrentUser:
    settings = get_settings()
    user = service.authenticate(db, body.login, body.password)
    session = start_session(db, user.id, user.kind)

    response.set_cookie(
        settings.session_cookie,
        session.id,
        max_age=settings.session_ttl_minutes * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )

    return user


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: DB) -> None:
    settings = get_settings()
    session_id = request.cookies.get(settings.session_cookie)

    if session_id:
        end_session(db, session_id)

    response.delete_cookie(settings.session_cookie)


@router.get("/auth/me")
def me(user: CurrentUserDep) -> CurrentUser:
    return user


@router.get("/wallet")
def read_wallet(
    user: Annotated[CurrentUser, Depends(require_role("CUSTOMER", "AGENT"))],
    db: DB,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> WalletView:
    wallet = service.wallet_of(db, user.id)
    bal = service.balance(db, wallet.id)
    entries = service.ledger_history(db, wallet.id, limit=limit, offset=offset)

    return WalletView(
        id=wallet.id,
        currency=wallet.currency,
        available=bal.available,
        held=bal.held,
        entries=[LedgerEntryView.model_validate(e) for e in entries],
    )


@router.post("/wallet/topup", status_code=201)
def card_topup(
    body: CardTopUpRequest,
    user: Annotated[CurrentUser, Depends(require_role("CUSTOMER"))],
    db: DB,
) -> TopUpView:
    return TopUpView.model_validate(service.topup_card(db, user.id, body.amount, user.actor))


@router.post("/agent/topups", status_code=201)
def agent_topup(
    body: AgentTopUpRequest,
    user: Annotated[CurrentUser, Depends(require_role("AGENT"))],
    db: DB,
) -> TopUpView:
    row = service.topup_agent_cash(db, user.id, body.customer_phone, body.amount, user.actor)

    return TopUpView.model_validate(row)


@router.post("/accounts/verification-requests", status_code=201)
def create_verification_request(
    body: VerificationSubmitRequest,
    user: Annotated[CurrentUser, Depends(require_role("CUSTOMER"))],
    db: DB,
) -> VerificationView:
    return VerificationView.model_validate(
        service.submit_verification(db, user.id, body.document_ref)
    )


@router.post("/admin/verification-requests/{request_id}/approve")
def approve_verification_request(
    request_id: UUID,
    user: Annotated[CurrentUser, Depends(require_role("ADMIN"))],
    db: DB,
) -> VerificationView:
    req, _ = service.approve_verification(db, request_id, user.actor)

    return VerificationView.model_validate(req)


@router.get("/admin/audit-logs")
def read_audit_logs(
    _user: Annotated[CurrentUser, Depends(require_role("ADMIN", "FINANCE", "RISK", "SUPPORT"))],
    db: DB,
    audit_type: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[AuditLogView]:
    rows = service.list_audit_logs(db, audit_type=audit_type, limit=limit, offset=offset)

    return [AuditLogView.model_validate(row) for row in rows]


@router.post("/admin/accounts/{account_id}/block", status_code=201)
def block_account(
    account_id: UUID,
    body: BlockRequest,
    user: Annotated[CurrentUser, Depends(require_role("SUPPORT", "ADMIN", "RISK"))],
    db: DB,
) -> BlockView:
    block = service.block_account(
        db,
        account_id,
        body.reason_code,
        user.actor,
        blocked_until=body.blocked_until,
    )

    return BlockView.model_validate(block)


@router.post("/admin/accounts/{account_id}/unblock")
def unblock_account(
    account_id: UUID,
    body: UnblockRequest,
    user: Annotated[CurrentUser, Depends(require_role("SUPPORT", "ADMIN", "RISK"))],
    db: DB,
) -> UnblockView:
    count = service.unblock_account(db, account_id, body.reason_code, user.actor)

    return UnblockView(account_holder_id=account_id, unblocked_count=count)
