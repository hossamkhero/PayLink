"""Endpoints: the customer's billers page (US-06, FR-7) and the admin's catalog (US-07, FR-6)."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from paylink.catalog import service
from paylink.catalog.models import Biller, BillerService
from paylink.shared.auth import CurrentUser, CurrentUserDep, require_role
from paylink.shared.db import DB

router = APIRouter(tags=["catalog"])

Status = Literal["ACTIVE", "DISABLED"]
AdminDep = Annotated[CurrentUser, Depends(require_role("ADMIN"))]


# What a customer sees


class ServiceView(BaseModel):
    """One thing a customer can pay for, and the inputs it needs (e.g. ["meterNumber"])."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    category: str
    required_fields: list[str]


class BillerView(BaseModel):
    """A biller as a customer sees it. Adapter settings and timeouts stay internal."""

    id: UUID
    code: str
    name: str
    services: list[ServiceView]


@router.get("/billers")
def list_billers(user: CurrentUserDep, db: DB) -> list[BillerView]:
    """The active billers and services a customer can pay (US-06)."""
    return [
        BillerView(
            id=listing.biller.id,
            code=listing.biller.code,
            name=listing.biller.name,
            services=[ServiceView.model_validate(s) for s in listing.services],
        )
        for listing in service.browse(db)
    ]


# What an admin sees and sends


class AdminServiceView(ServiceView):
    biller_id: UUID
    status: str


class AdminBillerView(BaseModel):
    """Everything about a biller, adapter settings included."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    protocol: str
    adapter_key: str
    status: str
    timeout_seconds: int
    config: dict[str, Any]
    services: list[AdminServiceView]


class NewBiller(BaseModel):
    code: str = Field(min_length=1)
    name: str = Field(min_length=1)
    protocol: str = Field(min_length=1)
    adapter_key: str = Field(min_length=1)
    status: Status = "ACTIVE"
    timeout_seconds: int = Field(default=10, gt=0)
    config: dict[str, Any] = {}
    reason: str | None = None


class BillerChanges(BaseModel):
    """Only the fields sent are changed. A biller's code never changes: payments refer to it."""

    name: str | None = Field(default=None, min_length=1)
    protocol: str | None = Field(default=None, min_length=1)
    adapter_key: str | None = Field(default=None, min_length=1)
    status: Status | None = None
    timeout_seconds: int | None = Field(default=None, gt=0)
    config: dict[str, Any] | None = None
    reason: str | None = None


class NewService(BaseModel):
    code: str = Field(min_length=1)
    name: str = Field(min_length=1)
    category: str = Field(min_length=1)
    required_fields: list[str] = []
    status: Status = "ACTIVE"
    reason: str | None = None


class ServiceChanges(BaseModel):
    name: str | None = Field(default=None, min_length=1)
    category: str | None = Field(default=None, min_length=1)
    required_fields: list[str] | None = None
    status: Status | None = None
    reason: str | None = None


def biller_view(biller: Biller, services: list[BillerService]) -> AdminBillerView:
    return AdminBillerView(
        id=biller.id,
        code=biller.code,
        name=biller.name,
        protocol=biller.protocol,
        adapter_key=biller.adapter_key,
        status=biller.status,
        timeout_seconds=biller.timeout_seconds,
        config=biller.config,
        services=[AdminServiceView.model_validate(s) for s in services],
    )


def given(body: BaseModel) -> dict[str, Any]:
    """The fields the admin sent, without the reason. A field sent as null is left alone."""
    return body.model_dump(exclude_none=True, exclude={"reason"})


@router.get("/admin/billers")
def admin_list_billers(admin: AdminDep, db: DB) -> list[AdminBillerView]:
    return [biller_view(item.biller, list(item.services)) for item in service.admin_listing(db)]


@router.post("/admin/billers", status_code=201)
def admin_create_biller(body: NewBiller, admin: AdminDep, db: DB) -> AdminBillerView:
    biller = service.create_biller(db, admin.actor, given(body), body.reason)

    return biller_view(biller, [])


@router.patch("/admin/billers/{biller_id}")
def admin_update_biller(
    biller_id: UUID, body: BillerChanges, admin: AdminDep, db: DB
) -> AdminBillerView:
    biller = service.update_biller(db, admin.actor, biller_id, given(body), body.reason)

    return biller_view(biller, list(service.services_of(db, biller.id)))


@router.post("/admin/billers/{biller_id}/services", status_code=201)
def admin_create_service(
    biller_id: UUID, body: NewService, admin: AdminDep, db: DB
) -> AdminServiceView:
    created = service.create_service(db, admin.actor, biller_id, given(body), body.reason)

    return AdminServiceView.model_validate(created)


@router.patch("/admin/services/{service_id}")
def admin_update_service(
    service_id: UUID, body: ServiceChanges, admin: AdminDep, db: DB
) -> AdminServiceView:
    updated = service.update_service(db, admin.actor, service_id, given(body), body.reason)

    return AdminServiceView.model_validate(updated)
