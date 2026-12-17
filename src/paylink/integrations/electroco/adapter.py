"""ElectroCo API v2 adapter. Protocol-specific signing and piaster conversion stay here."""

import hashlib
import hmac
import json
from decimal import Decimal
from typing import Any
from urllib.parse import quote

import httpx

from paylink.integrations.base import (
    BillerAccepted,
    BillerAdapter,
    BillerError,
    BillerRefused,
    BillerTimedOut,
    PayRequest,
)
from paylink.integrations.registry import register
from paylink.shared.money import money


@register("electroco")
class ElectroCoAdapter(BillerAdapter):
    """ElectroCo v2: renamed fields, integer piasters, HMAC-SHA256 request signatures."""

    def __init__(self, config: dict[str, Any], timeout_seconds: int) -> None:
        super().__init__(config, timeout_seconds)
        self.base_url = str(config.get("base_url", "http://electroco:8001")).rstrip("/")
        self.secret = str(config.get("signing_secret", "local-electroco-secret"))

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        body = json.dumps(payload or {}, separators=(",", ":"), sort_keys=True).encode()
        canonical = b"\n".join((method.upper().encode(), path.encode(), body))
        signature = hmac.new(self.secret.encode(), canonical, hashlib.sha256).hexdigest()
        headers = {
            "Content-Type": "application/json",
            "X-ElectroCo-Key": str(self.config.get("key_id", "paylink-local")),
            "X-ElectroCo-Signature": signature,
        }

        try:
            response = httpx.request(
                method,
                f"{self.base_url}{path}",
                content=body,
                headers=headers,
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            return response.json()
        except httpx.TimeoutException:
            raise _TimedOut from None
        except (httpx.HTTPError, ValueError) as error:
            raise _BillerFailure(str(error)) from error

    def inquire(
        self, input_fields: dict[str, str]
    ) -> BillerAccepted | BillerRefused | BillerTimedOut | BillerError:
        meter_id = quote(input_fields.get("meterNumber", ""), safe="")
        try:
            data = self._request("GET", f"/v2/bills/{meter_id}")
        except _TimedOut:
            return BillerTimedOut(raw_code="TIMEOUT")
        except _BillerFailure as error:
            return BillerError(raw_code="ELECTROCO_UNAVAILABLE", message=str(error))

        if data.get("status") != "found":
            return BillerRefused(
                raw_code=str(data.get("error_code", "BILL_NOT_FOUND")),
                reason="Bill not found.",
            )
        return BillerAccepted(
            biller_reference=str(data.get("bill_reference", meter_id)),
            amount_due=money(
                Decimal(str(data["amount_piasters"])) / Decimal("100")
            ),
        )

    def pay(
        self, request: PayRequest
    ) -> BillerAccepted | BillerRefused | BillerTimedOut | BillerError:
        payload = {
            "reference_id": request.reference,
            "meter_id": request.input_fields.get("meterNumber", ""),
            "amount_piasters": int(request.amount * 100),
        }
        try:
            data = self._request("POST", "/v2/payments", payload)
        except _TimedOut:
            return BillerTimedOut(raw_code="TIMEOUT")
        except _BillerFailure as error:
            return BillerError(raw_code="ELECTROCO_UNAVAILABLE", message=str(error))

        if data.get("status") == "paid":
            return BillerAccepted(
                biller_reference=str(data.get("transaction_id", request.reference))
            )
        return BillerRefused(
            raw_code=str(data.get("error_code", "PAYMENT_REFUSED")),
            reason=str(data.get("message", "ElectroCo refused the payment.")),
        )

    def check_status(
        self, reference: str
    ) -> BillerAccepted | BillerRefused | BillerTimedOut | BillerError:
        try:
            data = self._request(
                "GET", f"/v2/payments/{quote(reference, safe='')}"
            )
        except _TimedOut:
            return BillerTimedOut(raw_code="TIMEOUT")
        except _BillerFailure as error:
            return BillerError(raw_code="ELECTROCO_UNAVAILABLE", message=str(error))

        if data.get("status") == "paid":
            return BillerAccepted(
                biller_reference=str(data.get("transaction_id", reference))
            )
        if data.get("status") == "failed":
            return BillerRefused(
                raw_code=str(data.get("error_code", "PAYMENT_FAILED")),
                reason="Payment failed.",
            )
        return BillerTimedOut(raw_code="PENDING")


class _TimedOut(Exception):
    pass


class _BillerFailure(Exception):
    pass
