"""FR-7 and FR-6 at the service level: what payments and the customer view read from the catalog.

Disabling a biller stops new payments to it but must not strand the ones already on their way, so
reading a disabled biller is allowed and starting a payment to it is not (US-07 AC2).
"""

from collections.abc import Callable
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from paylink.catalog import service as catalog
from paylink.catalog.models import Biller, BillerService
from paylink.shared.errors import NotFound, Unprocessable


def ids(billers) -> set:
    return {biller.id for biller in billers}


# Browsing (US-06)


def test_list_active_returns_active_billers_and_hides_disabled_ones(
    db: Session, make_biller: Callable[..., Biller]
) -> None:
    active = make_biller("ElectroCo")
    disabled = make_biller("AquaCo", status="DISABLED")

    listed = ids(catalog.list_active(db))

    assert active.id in listed
    assert disabled.id not in listed


def test_browse_lists_each_active_biller_with_the_inputs_its_services_need(
    db: Session,
    make_biller: Callable[..., Biller],
    make_biller_service: Callable[..., BillerService],
) -> None:
    biller = make_biller("ElectroCo")
    service = make_biller_service(biller, "ELECTRICITY", ["meterNumber"])

    listing = next(item for item in catalog.browse(db) if item.biller.id == biller.id)

    assert [s.id for s in listing.services] == [service.id]
    assert listing.services[0].required_fields == ["meterNumber"]


def test_browse_hides_disabled_billers_and_disabled_services(
    db: Session,
    make_biller: Callable[..., Biller],
    make_biller_service: Callable[..., BillerService],
) -> None:
    disabled_biller = make_biller("AquaCo", status="DISABLED")
    make_biller_service(disabled_biller, "WATER")
    biller = make_biller("TopUpNet")
    visible = make_biller_service(biller, "MOBILE", ["phoneNumber"])
    make_biller_service(biller, "BUNDLE", ["phoneNumber"], status="DISABLED")

    listings = {item.biller.id: item for item in catalog.browse(db)}

    assert disabled_biller.id not in listings
    assert [s.id for s in listings[biller.id].services] == [visible.id]


def test_browse_hides_a_biller_with_nothing_left_to_pay(
    db: Session,
    make_biller: Callable[..., Biller],
    make_biller_service: Callable[..., BillerService],
) -> None:
    biller = make_biller("NetCo")
    make_biller_service(biller, "INTERNET", status="DISABLED")

    assert biller.id not in {item.biller.id for item in catalog.browse(db)}


# Looking one up (the contract payments uses)


def test_get_biller_and_get_service_return_them_even_when_disabled(
    db: Session,
    make_biller: Callable[..., Biller],
    make_biller_service: Callable[..., BillerService],
) -> None:
    # A payment already in flight still needs its biller's adapter settings after a disable.
    biller = make_biller("AquaCo", status="DISABLED")
    service = make_biller_service(biller, "WATER", status="DISABLED")

    assert catalog.get_biller(db, biller.id).id == biller.id
    assert catalog.get_service(db, service.id).id == service.id


def test_an_unknown_biller_is_not_found(db: Session) -> None:
    with pytest.raises(NotFound) as error:
        catalog.get_biller(db, uuid4())

    assert error.value.code == "BILLER_NOT_FOUND"


def test_an_unknown_service_is_not_found(db: Session) -> None:
    with pytest.raises(NotFound) as error:
        catalog.get_service(db, uuid4())

    assert error.value.code == "SERVICE_NOT_FOUND"


# Starting a new payment (US-07 AC2)


def test_a_new_payment_may_use_an_active_service_of_an_active_biller(
    db: Session,
    make_biller: Callable[..., Biller],
    make_biller_service: Callable[..., BillerService],
) -> None:
    service = make_biller_service(make_biller("ElectroCo"))

    assert catalog.get_payable_service(db, service.id).id == service.id


def test_a_new_payment_to_a_disabled_biller_is_refused(
    db: Session,
    make_biller: Callable[..., Biller],
    make_biller_service: Callable[..., BillerService],
) -> None:
    service = make_biller_service(make_biller("AquaCo", status="DISABLED"))

    with pytest.raises(Unprocessable) as error:
        catalog.get_payable_service(db, service.id)

    assert error.value.code == "BILLER_DISABLED"


def test_a_new_payment_for_a_disabled_service_is_refused(
    db: Session,
    make_biller: Callable[..., Biller],
    make_biller_service: Callable[..., BillerService],
) -> None:
    service = make_biller_service(make_biller("TopUpNet"), status="DISABLED")

    with pytest.raises(Unprocessable) as error:
        catalog.get_payable_service(db, service.id)

    assert error.value.code == "SERVICE_DISABLED"
