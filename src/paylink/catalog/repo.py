"""Database queries for this module's tables."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.catalog.models import Biller, BillerService

ACTIVE = "ACTIVE"


def get_biller(db: Session, biller_id: UUID) -> Biller | None:
    return db.get(Biller, biller_id)


def get_service(db: Session, service_id: UUID) -> BillerService | None:
    return db.get(BillerService, service_id)


def active_billers(db: Session) -> Sequence[Biller]:
    return db.scalars(select(Biller).where(Biller.status == ACTIVE).order_by(Biller.name)).all()


def active_services(db: Session, biller_ids: Sequence[UUID]) -> Sequence[BillerService]:
    """The services customers can still pay for, among these billers."""
    return db.scalars(
        select(BillerService)
        .where(BillerService.biller_id.in_(biller_ids), BillerService.status == ACTIVE)
        .order_by(BillerService.name)
    ).all()


def all_billers(db: Session) -> Sequence[Biller]:
    return db.scalars(select(Biller).order_by(Biller.name)).all()


def services_of(db: Session, biller_ids: Sequence[UUID]) -> Sequence[BillerService]:
    """Every service of these billers, whatever its status."""
    return db.scalars(
        select(BillerService)
        .where(BillerService.biller_id.in_(biller_ids))
        .order_by(BillerService.name)
    ).all()
