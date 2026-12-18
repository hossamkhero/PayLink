"""Admin endpoints for viewing and updating payment limit policies (FR-24)."""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from paylink.accounts import service as accounts
from paylink.shared.auth import CurrentUser, require_role
from paylink.shared.db import DB

router = APIRouter(tags=["fraud"])


class LimitPolicyView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    verification_level: str
    single_limit: Decimal
    daily_limit: Decimal


class LimitPolicyUpdateRequest(BaseModel):
    single_limit: Decimal
    daily_limit: Decimal


@router.get("/admin/limit-policies")
def list_limit_policies(
    _user: Annotated[CurrentUser, Depends(require_role("ADMIN", "RISK"))],
    db: DB,
) -> list[LimitPolicyView]:
    return [LimitPolicyView.model_validate(row) for row in accounts.list_limit_policies(db)]


@router.put("/admin/limit-policies/{verification_level}")
def update_limit_policy(
    verification_level: str,
    body: LimitPolicyUpdateRequest,
    user: Annotated[CurrentUser, Depends(require_role("ADMIN"))],
    db: DB,
) -> LimitPolicyView:
    policy = accounts.update_limit_policy(
        db, verification_level, body.single_limit, body.daily_limit, user.actor
    )

    return LimitPolicyView.model_validate(policy)
