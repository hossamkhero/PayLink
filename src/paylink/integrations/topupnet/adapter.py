"""TopUpNet REST adapter. Acceptance is pending until its callback arrives."""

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


@register("topupnet")
class TopUpNetAdapter(BillerAdapter):
    def __init__(self, config: dict[str, Any], timeout_seconds: int) -> None:
        super().__init__(config, timeout_seconds)
        self.base_url = str(config.get("base_url", "http://topupnet:8003")).rstrip("/")

    def _post(self, path: str, payload: dict) -> dict:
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
            raise TopUpTransportError(str(error)) from error

    def inquire(
        self, input_fields: dict[str, str]
    ) -> BillerAccepted | BillerRefused | BillerTimedOut | BillerError:
        # TopUpNet prices are supplied by the mobile operator's tariff endpoint.
        try:
            data = self._post(
                "/v1/inquiries",
                {"phone_number": input_fields.get("phoneNumber", "")},
            )
        except TopUpTimeout:
            return BillerTimedOut(raw_code="TIMEOUT")
        except TopUpTransportError as error:
            return BillerError(raw_code="TOPUPNET_UNAVAILABLE", message=str(error))
        if data.get("status") != "found":
            return BillerRefused(
                raw_code=str(data.get("error_code", "INVALID_NUMBER")),
                reason="Invalid mobile number.",
            )
        return BillerAccepted(
            biller_reference=str(data.get("inquiry_id", input_fields.get("phoneNumber", ""))),
            amount_due=money(data["amount_due"]),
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
            return BillerError(raw_code="TOPUPNET_UNAVAILABLE", message=str(error))
        if data.get("status") == "accepted":
            return BillerPending(biller_reference=str(data.get("topup_id", request.reference)))
        return BillerRefused(
            raw_code=str(data.get("error_code", "TOPUP_REFUSED")),
            reason=str(data.get("message", "TopUpNet refused the top-up.")),
        )

    def check_status(
        self, reference: str
    ) -> BillerAccepted | BillerRefused | BillerTimedOut | BillerError:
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
            return BillerError(raw_code="TOPUPNET_UNAVAILABLE", message=str(error))
        if data.get("status") == "success":
            return BillerAccepted(biller_reference=str(data.get("topup_id", reference)))
        if data.get("status") == "failed":
            return BillerRefused(raw_code="TOPUP_FAILED", reason="TopUpNet reports top-up failure.")
        return BillerTimedOut(raw_code="PENDING")


class TopUpTimeout(Exception):
    pass


class TopUpTransportError(Exception):
    pass
