"""Notification endpoints."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from paylink.notifications import service
from paylink.shared.auth import CurrentUser, CurrentUserDep, require_role
from paylink.shared.db import DB

router = APIRouter(tags=["notifications"])


class NotificationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    payment_id: UUID
    channel: str
    message: str
    status: str
    attempts: int
    last_error: str | None
    next_attempt_at: datetime | None
    sent_at: datetime | None
    created_at: datetime


@router.get("/notifications")
def list_my_notifications(user: CurrentUserDep, db: DB) -> list[NotificationView]:
    return [NotificationView.model_validate(row) for row in service.list_for_holder(db, user.id)]


@router.post("/admin/notifications/dispatch")
def dispatch_notifications(
    _user: Annotated[CurrentUser, Depends(require_role("ADMIN", "SUPPORT"))],
    db: DB,
) -> list[NotificationView]:
    return [NotificationView.model_validate(row) for row in service.dispatch_due(db)]
