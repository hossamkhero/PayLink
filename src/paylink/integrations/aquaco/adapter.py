"""AquaCo SOAP-style XML adapter. SOAP field names and faults are isolated here."""

from decimal import InvalidOperation
from typing import Any
from xml.etree import ElementTree as ET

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


@register("aquaco")
class AquaCoAdapter(BillerAdapter):
    def __init__(self, config: dict[str, Any], timeout_seconds: int) -> None:
        super().__init__(config, timeout_seconds)

        self.url = str(config.get("base_url", "http://aquaco:8002")).rstrip("/") + "/soap"

    def _call(self, operation: str, fields: dict[str, str]) -> ET.Element:
        envelope = ET.Element("Envelope")
        body = ET.SubElement(envelope, "Body")
        action = ET.SubElement(body, operation)

        for name, value in fields.items():
            ET.SubElement(action, name).text = value

        payload = ET.tostring(envelope, encoding="utf-8", xml_declaration=True)

        try:
            response = httpx.post(
                self.url,
                content=payload,
                headers={"Content-Type": "text/xml; charset=utf-8"},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()

            root = ET.fromstring(response.content)
            fault = root.find(".//Fault")

            if fault is not None:
                raise AquaCoFault(
                    fault.findtext("Code", "AQUACO_ERROR"),
                    fault.findtext("Message", "AquaCo refused the request."),
                )

            return root
        except httpx.TimeoutException:
            raise AquaCoTimeout from None
        except (httpx.HTTPError, ET.ParseError) as error:
            status = (
                error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
            )

            raise AquaCoTransportError(str(error), http_status=status) from error

    def inquire(
        self, input_fields: dict[str, str]
    ) -> BillerAccepted | BillerRefused | BillerTimedOut | BillerError:
        try:
            root = self._call(
                "GetWaterBill",
                {"AccountNo": input_fields.get("accountNumber", "")},
            )
        except AquaCoTimeout:
            return BillerTimedOut(raw_code="TIMEOUT")
        except AquaCoFault as fault:
            return BillerRefused(raw_code=fault.code, reason=fault.message)
        except AquaCoTransportError as error:
            return BillerError(
                raw_code="AQUACO_UNAVAILABLE",
                message=str(error),
                details={"http_status": error.http_status} if error.http_status else {},
            )

        amount = root.findtext(".//AmountDue")

        if amount is None:
            return BillerError(
                raw_code="INVALID_RESPONSE",
                message="AquaCo omitted AmountDue.",
            )

        try:
            amount_due = money(amount)
        except (InvalidOperation, ValueError):
            return BillerError(
                raw_code="INVALID_RESPONSE",
                message="AquaCo returned an invalid AmountDue value.",
            )

        return BillerAccepted(
            biller_reference=root.findtext(".//BillRef", input_fields.get("accountNumber", "")),
            amount_due=amount_due,
        )

    def pay(
        self, request: PayRequest
    ) -> BillerAccepted | BillerRefused | BillerTimedOut | BillerError:
        try:
            root = self._call(
                "PayWaterBill",
                {
                    "AccountNo": request.input_fields.get("accountNumber", ""),
                    "BillRef": request.reference,
                    "PaymentAmount": str(request.amount),
                },
            )
        except AquaCoTimeout:
            return BillerTimedOut(raw_code="TIMEOUT")
        except AquaCoFault as fault:
            return BillerRefused(raw_code=fault.code, reason=fault.message)
        except AquaCoTransportError as error:
            return BillerError(
                raw_code="AQUACO_UNAVAILABLE",
                message=str(error),
                details={"http_status": error.http_status} if error.http_status else {},
            )

        result = root.find(".//PayWaterBillResponse")

        if result is None:
            return BillerError(
                raw_code="INVALID_RESPONSE",
                message="AquaCo omitted PayWaterBillResponse.",
            )

        return BillerAccepted(biller_reference=result.findtext("ReceiptNo", request.reference))

    def check_status(
        self, reference: str
    ) -> BillerAccepted | BillerRefused | BillerPending | BillerTimedOut | BillerError:
        try:
            root = self._call("GetPaymentStatus", {"PayLinkRef": reference})
        except AquaCoTimeout:
            return BillerTimedOut(raw_code="TIMEOUT")
        except AquaCoFault as fault:
            return BillerRefused(raw_code=fault.code, reason=fault.message)
        except AquaCoTransportError as error:
            return BillerError(
                raw_code="AQUACO_UNAVAILABLE",
                message=str(error),
                details={"http_status": error.http_status} if error.http_status else {},
            )

        status = root.findtext(".//PaymentStatus", "pending").lower()

        if status == "paid":
            return BillerAccepted(biller_reference=root.findtext(".//ReceiptNo", reference))

        if status == "failed":
            return BillerRefused(
                raw_code="PAYMENT_FAILED",
                reason="AquaCo reports payment failure.",
            )

        return BillerPending(raw_code="PENDING")


class AquaCoTimeout(Exception):
    pass


class AquaCoTransportError(Exception):
    def __init__(self, message: str, *, http_status: int | None = None) -> None:
        super().__init__(message)

        self.http_status = http_status


class AquaCoFault(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
