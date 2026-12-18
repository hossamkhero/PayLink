"""Admin endpoints for managing fee rules and promotions without redeploying (FR-24)."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from paylink.fees import service
from paylink.shared.auth import CurrentUser, require_role
from paylink.shared.db import DB

router = APIRouter(tags=["fees"])


class TierIn(BaseModel):
    min_amount: Decimal
    max_amount: Decimal | None = None
    fee: Decimal


class FeeRuleUpsertRequest(BaseModel):
    fee_type: str
    fixed_amount: Decimal | None = None
    percentage: Decimal | None = None
    min_fee: Decimal | None = None
    tiers: list[TierIn] | None = None


class FeeRuleView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    biller_service_id: UUID
    fee_type: str
    fixed_amount: Decimal | None
    percentage: Decimal | None
    min_fee: Decimal | None


class PromotionCreateRequest(BaseModel):
    biller_id: UUID | None = None
    biller_service_id: UUID | None = None
    fee_override: Decimal = Decimal("0.00")
    starts_at: datetime
    ends_at: datetime


class PromotionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    biller_id: UUID | None
    biller_service_id: UUID | None
    fee_override: Decimal
    starts_at: datetime
    ends_at: datetime
    active: bool


@router.get("/admin/fee-rules")
def list_fee_rules(
    _user: Annotated[CurrentUser, Depends(require_role("ADMIN"))],
    db: DB,
) -> list[FeeRuleView]:
    return [FeeRuleView.model_validate(rule) for rule in service.list_fee_rules(db)]


@router.put("/admin/fee-rules/{service_id}")
def upsert_fee_rule(
    service_id: UUID,
    body: FeeRuleUpsertRequest,
    user: Annotated[CurrentUser, Depends(require_role("ADMIN"))],
    db: DB,
) -> FeeRuleView:
    tiers = (
        None
        if body.tiers is None
        else [service.TierInput(t.min_amount, t.max_amount, t.fee) for t in body.tiers]
    )
    rule = service.upsert_fee_rule(
        db,
        service_id,
        body.fee_type,
        user.actor,
        fixed_amount=body.fixed_amount,
        percentage=body.percentage,
        min_fee=body.min_fee,
        tiers=tiers,
    )

    return FeeRuleView.model_validate(rule)


@router.post("/admin/promotions", status_code=201)
def create_promotion(
    body: PromotionCreateRequest,
    user: Annotated[CurrentUser, Depends(require_role("ADMIN"))],
    db: DB,
) -> PromotionView:
    promo = service.create_promotion(
        db,
        biller_id=body.biller_id,
        biller_service_id=body.biller_service_id,
        fee_override=body.fee_override,
        starts_at=body.starts_at,
        ends_at=body.ends_at,
        actor=user.actor,
    )

    return PromotionView.model_validate(promo)
