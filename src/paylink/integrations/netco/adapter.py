"""NetCo REST adapter, added without modifying any existing module (US-08, NFR-4)."""

from decimal import InvalidOperation
from typing import Any
from urllib.parse import quote

import httpx

from paylink.integrations.base import (
    BillerAccepted,
    BillerAdapter,
    BillerError,
    BillerPending,
    BillerRefused,
    BillerTimedOut,
    PayRequest,
)
from paylink.integrations.registry import register
from paylink.shared.money import money

REFUSED_STATUSES = {"failed", "refused", "rejected"}


@register("netco")
class NetCoAdapter(BillerAdapter):
    """REST/JSON adapter for NetCo internet bills."""

    def __init__(self, config: dict[str, Any], timeout_seconds: int) -> None:
        super().__init__(config, timeout_seconds)

        self.base_url = str(config.get("base_url", "http://netco:8004")).rstrip("/")

    def inquire(
        self, input_fields: dict[str, str]
    ) -> BillerAccepted | BillerRefused | BillerTimedOut | BillerError:
        subscriber = quote(input_fields.get("subscriberId", ""), safe="")

        try:
            response = httpx.get(
                f"{self.base_url}/v1/subscribers/{subscriber}/invoice",
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            data = response.json()
        except httpx.TimeoutException:
            return BillerTimedOut(raw_code="TIMEOUT")
        except (httpx.HTTPError, ValueError) as error:
            return BillerError(raw_code="NETCO_UNAVAILABLE", message=str(error))

        if data.get("status") != "due":
            return BillerRefused(
                raw_code=str(data.get("error_code", "NO_INVOICE_DUE")),
                reason="No internet invoice is due for this subscriber.",
            )

        try:
            amount_due = money(str(data["amount_egp"]))
        except (KeyError, InvalidOperation, ValueError):
            return BillerError(raw_code="INVALID_RESPONSE", message="NetCo omitted amount_egp.")

        return BillerAccepted(
            biller_reference=str(data.get("invoice_id", subscriber)),
            amount_due=amount_due,
        )

    def pay(
        self, request: PayRequest
    ) -> BillerAccepted | BillerRefused | BillerTimedOut | BillerError:
        payload = {
            "reference": request.reference,
            "subscriber_id": request.input_fields.get("subscriberId", ""),
            "amount_egp": f"{money(request.amount):.2f}",
        }

        try:
            response = httpx.post(
                f"{self.base_url}/v1/invoices/pay",
                json=payload,
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            data = response.json()
        except httpx.TimeoutException:
            return BillerTimedOut(raw_code="TIMEOUT")
        except (httpx.HTTPError, ValueError) as error:
            return BillerError(raw_code="NETCO_UNAVAILABLE", message=str(error))

        status = str(data.get("status", "")).lower()

        if status == "paid":
            return BillerAccepted(biller_reference=str(data.get("receipt_id", request.reference)))

        if status in REFUSED_STATUSES:
            return BillerRefused(
                raw_code=str(data.get("error_code", "PAYMENT_REFUSED")),
                reason=str(data.get("message", "NetCo refused the payment.")),
            )

        return BillerError(raw_code="INVALID_RESPONSE", message="Unexpected NetCo payment status.")

    def check_status(
        self, reference: str
    ) -> BillerAccepted | BillerRefused | BillerPending | BillerTimedOut | BillerError:
        try:
            response = httpx.get(
                f"{self.base_url}/v1/invoices/pay/{quote(reference, safe='')}",
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            data = response.json()
        except httpx.TimeoutException:
            return BillerTimedOut(raw_code="TIMEOUT")
        except (httpx.HTTPError, ValueError) as error:
            return BillerError(raw_code="NETCO_UNAVAILABLE", message=str(error))

        status = str(data.get("status", "")).lower()

        if status == "paid":
            return BillerAccepted(biller_reference=str(data.get("receipt_id", reference)))

        if status in REFUSED_STATUSES:
            return BillerRefused(raw_code="PAYMENT_FAILED", reason="NetCo reports payment failure.")

        return BillerPending(raw_code="PENDING")
