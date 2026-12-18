"""TopUpNet REST adapter. Acceptance is pending until its callback arrives."""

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


@register("topupnet")
class TopUpNetAdapter(BillerAdapter):
    def __init__(self, config: dict[str, Any], timeout_seconds: int) -> None:
        super().__init__(config, timeout_seconds)

        self.base_url = str(config.get("base_url", "http://topupnet:8003")).rstrip("/")

    def _post(self, path: str, payload: dict[str, Any]) -> dict:
        try:
            response = httpx.post(
                f"{self.base_url}{path}",
                json=payload,
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()

            return response.json()
        except httpx.TimeoutException:
            raise TopUpTimeout from None
        except (httpx.HTTPError, ValueError) as error:
            status = (
                error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
            )

            raise TopUpTransportError(str(error), http_status=status) from error

    def inquire(
        self, input_fields: dict[str, str]
    ) -> BillerAccepted | BillerRefused | BillerTimedOut | BillerError:
        try:
            data = self._post(
                "/v1/inquiries",
                {"phone_number": input_fields.get("phoneNumber", "")},
            )
        except TopUpTimeout:
            return BillerTimedOut(raw_code="TIMEOUT")
        except TopUpTransportError as error:
            return BillerError(
                raw_code="TOPUPNET_UNAVAILABLE",
                message=str(error),
                details={"http_status": error.http_status} if error.http_status else {},
            )

        if data.get("status") != "found":
            return BillerRefused(
                raw_code=str(data.get("error_code", "INVALID_NUMBER")),
                reason="Invalid mobile number.",
            )

        if "amount_due" not in data:
            return BillerError(
                raw_code="INVALID_RESPONSE",
                message="TopUpNet omitted amount_due.",
            )

        try:
            amount_due = money(str(data["amount_due"]))
        except (InvalidOperation, ValueError):
            return BillerError(
                raw_code="INVALID_RESPONSE",
                message="TopUpNet returned an invalid amount_due value.",
            )

        return BillerAccepted(
            biller_reference=str(data.get("inquiry_id", input_fields.get("phoneNumber", ""))),
            amount_due=amount_due,
        )

    def pay(
        self, request: PayRequest
    ) -> BillerPending | BillerRefused | BillerTimedOut | BillerError:
        payload = {
            "phone_number": request.input_fields.get("phoneNumber", ""),
            "amount": str(request.amount),
            "reference": request.reference,
            "callback_url": request.callback_url or self.config.get("callback_url", ""),
        }

        try:
            data = self._post("/v1/topups", payload)
        except TopUpTimeout:
            return BillerTimedOut(raw_code="TIMEOUT")
        except TopUpTransportError as error:
            return BillerError(
                raw_code="TOPUPNET_UNAVAILABLE",
                message=str(error),
                details={"http_status": error.http_status} if error.http_status else {},
            )

        status = str(data.get("status", "")).lower()

        if status == "accepted":
            return BillerPending(biller_reference=str(data.get("topup_id", request.reference)))

        if status in REFUSED_STATUSES:
            return BillerRefused(
                raw_code=str(data.get("error_code", "TOPUP_REFUSED")),
                reason=str(data.get("message", "TopUpNet refused the top-up.")),
            )

        return BillerError(
            raw_code="INVALID_RESPONSE",
            message=f"TopUpNet returned unexpected top-up status: {data.get('status')!r}.",
        )

    def check_status(
        self, reference: str
    ) -> BillerAccepted | BillerRefused | BillerPending | BillerTimedOut | BillerError:
        try:
            response = httpx.get(
                f"{self.base_url}/v1/topups/{quote(reference, safe='')}",
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()

            data = response.json()
        except httpx.TimeoutException:
            return BillerTimedOut(raw_code="TIMEOUT")
        except (httpx.HTTPError, ValueError) as error:
            status = (
                error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
            )

            return BillerError(
                raw_code="TOPUPNET_UNAVAILABLE",
                message=str(error),
                details={"http_status": status} if status else {},
            )

        status = str(data.get("status", "")).lower()

        if status == "success":
            return BillerAccepted(biller_reference=str(data.get("topup_id", reference)))

        if status in REFUSED_STATUSES:
            return BillerRefused(raw_code="TOPUP_FAILED", reason="TopUpNet reports top-up failure.")

        return BillerPending(raw_code="PENDING")


class TopUpTimeout(Exception):
    pass


class TopUpTransportError(Exception):
    def __init__(self, message: str, *, http_status: int | None = None) -> None:
        super().__init__(message)

        self.http_status = http_status
