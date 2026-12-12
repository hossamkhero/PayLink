"""Use cases. This is the module's public interface: other modules call only this file."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paylink.catalog import repo
from paylink.catalog.models import Biller, BillerService
from paylink.shared.audit import Actor, record_admin
from paylink.shared.errors import Conflict, NotFound, Unprocessable

# Why an admin changed the catalog (BR-19). What they said about it goes in the audit details.
CATALOG_CHANGE = "ADMIN_CATALOG_CHANGE"

BILLER_FIELDS = ("code", "name", "protocol", "adapter_key", "status", "timeout_seconds", "config")
SERVICE_FIELDS = ("code", "name", "category", "required_fields", "status")


@dataclass(frozen=True)
class BillerListing:
    """An active biller and the services a customer can pay for there (US-06)."""

    biller: Biller
    services: Sequence[BillerService]


def list_active(db: Session) -> Sequence[Biller]:
    return repo.active_billers(db)


def browse(db: Session) -> Sequence[BillerListing]:
    """What the customer's billers page shows: active billers with their active services.

    A biller whose services are all disabled has nothing to pay for, so it is left out.
    """
    billers = repo.active_billers(db)
    services = repo.active_services(db, [biller.id for biller in billers])
    listings = []

    for biller in billers:
        own = [service for service in services if service.biller_id == biller.id]

        if own:
            listings.append(BillerListing(biller, own))

    return listings


def get_biller(db: Session, biller_id: UUID) -> Biller:
    """A biller in any status: a payment already in flight still needs its adapter settings."""
    biller = repo.get_biller(db, biller_id)

    if biller is None:
        raise NotFound("No biller has that id.", code="BILLER_NOT_FOUND")

    return biller


def get_service(db: Session, service_id: UUID) -> BillerService:
    """A service in any status. Use get_payable_service to start a new payment."""
    service = repo.get_service(db, service_id)

    if service is None:
        raise NotFound("No service has that id.", code="SERVICE_NOT_FOUND")

    return service


def get_payable_service(db: Session, service_id: UUID) -> BillerService:
    """The service, only if a new payment may start on it (US-07: disabling stops new payments).

    Payments already on their way never call this, so they carry on to a final state.
    """
    service = get_service(db, service_id)
    biller = get_biller(db, service.biller_id)

    if biller.status != repo.ACTIVE:
        raise Unprocessable("This biller is not taking payments.", code="BILLER_DISABLED")

    if service.status != repo.ACTIVE:
        raise Unprocessable("This service is not taking payments.", code="SERVICE_DISABLED")

    return service


# Managing the catalog (US-07, FR-6). Every change writes its audit row in the same transaction,
# so it is committed before the admin is told it worked (US-24).


def admin_listing(db: Session) -> Sequence[BillerListing]:
    """Every biller with every service, whatever its status: the admin's view."""
    billers = repo.all_billers(db)
    services = repo.services_of(db, [biller.id for biller in billers])

    return [
        BillerListing(biller, [s for s in services if s.biller_id == biller.id])
        for biller in billers
    ]


def services_of(db: Session, biller_id: UUID) -> Sequence[BillerService]:
    return repo.services_of(db, [biller_id])


def create_biller(db: Session, actor: Actor, data: dict, reason: str | None = None) -> Biller:
    biller = Biller(**data)

    add_unique(db, biller, "BILLER_CODE_TAKEN", "Another biller already has that code.")

    record_admin(
        db,
        actor,
        "BILLER_CREATED",
        CATALOG_CHANGE,
        "biller",
        biller.id,
        after=fields_of(biller, BILLER_FIELDS),
        details=reason_details(reason),
    )

    return biller


def update_biller(
    db: Session, actor: Actor, biller_id: UUID, changes: dict, reason: str | None = None
) -> Biller:
    biller = get_biller(db, biller_id)

    return apply_changes(db, actor, biller, "biller", "BILLER", changes, reason)


def create_service(
    db: Session, actor: Actor, biller_id: UUID, data: dict, reason: str | None = None
) -> BillerService:
    get_biller(db, biller_id)

    service = BillerService(biller_id=biller_id, **data)

    add_unique(
        db, service, "SERVICE_CODE_TAKEN", "That biller already has a service with that code."
    )

    record_admin(
        db,
        actor,
        "SERVICE_CREATED",
        CATALOG_CHANGE,
        "biller_service",
        service.id,
        after=fields_of(service, SERVICE_FIELDS),
        details=reason_details(reason),
    )

    return service


def update_service(
    db: Session, actor: Actor, service_id: UUID, changes: dict, reason: str | None = None
) -> BillerService:
    service = get_service(db, service_id)

    return apply_changes(db, actor, service, "biller_service", "SERVICE", changes, reason)


def add_unique(db: Session, row: Biller | BillerService, code: str, message: str) -> None:
    """Insert the row, turning a duplicate code into a 409 and leaving the session usable."""
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        raise Conflict(message, code=code) from None


def apply_changes(
    db: Session,
    actor: Actor,
    row: Biller | BillerService,
    entity_type: str,
    prefix: str,
    changes: dict,
    reason: str | None,
) -> Biller | BillerService:
    """Change only what differs, and audit what it was and what it became. No change, no audit."""
    changed = {name: value for name, value in changes.items() if getattr(row, name) != value}

    if not changed:
        return row

    before = {name: getattr(row, name) for name in changed}

    for name, value in changed.items():
        setattr(row, name, value)

    db.flush()

    record_admin(
        db,
        actor,
        change_action(prefix, changed),
        CATALOG_CHANGE,
        entity_type,
        row.id,
        before=before,
        after=changed,
        details=reason_details(reason),
    )

    return row


def change_action(prefix: str, changed: dict) -> str:
    """DISABLED or ENABLED when the status moved, UPDATED for any other edit."""
    if changed.get("status") == "DISABLED":
        return f"{prefix}_DISABLED"

    if changed.get("status") == "ACTIVE":
        return f"{prefix}_ENABLED"

    return f"{prefix}_UPDATED"


def fields_of(row: Biller | BillerService, names: Sequence[str]) -> dict:
    return {name: getattr(row, name) for name in names}


def reason_details(reason: str | None) -> dict | None:
    return None if reason is None else {"reason": reason}
