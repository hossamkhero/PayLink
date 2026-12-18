"""Mock AquaCo SOAP-style XML service with a 2-4 second response and business faults."""

import asyncio
import os
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

from fastapi import FastAPI, Request, Response

app = FastAPI(title="Mock AquaCo")
payments: dict[str, str] = {}

AMOUNT_DUE = Decimal("120.00")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/soap")
async def soap(request: Request):
    await asyncio.sleep(float(os.getenv("AQUACO_DELAY_SECONDS", "3")))

    root = ET.fromstring(await request.body())
    operation = root.find(".//Body/*")
    name = operation.tag if operation is not None else ""
    values = {child.tag: child.text or "" for child in list(operation or [])}
    response = ET.Element("Envelope")
    body = ET.SubElement(response, "Body")

    if name == "PayWaterBill":
        bill_ref = values.get("BillRef", "")

        try:
            amount = Decimal(values.get("PaymentAmount", "0"))
        except InvalidOperation:
            amount = Decimal("-1")

        # Refuse invalid or over-bill amounts, or when configured into refusal mode.
        if amount <= 0 or amount > AMOUNT_DUE:
            payments[bill_ref] = "failed"
            fault = ET.SubElement(body, "Fault")
            ET.SubElement(fault, "Code").text = "AMOUNT_EXCEEDS_BILL"
            ET.SubElement(fault, "Message").text = "Payment amount exceeds the outstanding bill."
        elif os.getenv("AQUACO_MODE") == "refuse":
            payments[bill_ref] = "failed"
            fault = ET.SubElement(body, "Fault")
            ET.SubElement(fault, "Code").text = "BILL_REJECTED"
            ET.SubElement(fault, "Message").text = "AquaCo refused the payment."
        else:
            payments[bill_ref] = "paid"
            result = ET.SubElement(body, "PayWaterBillResponse")
            ET.SubElement(result, "ReceiptNo").text = f"AQ-R-{bill_ref}"
    elif name == "GetWaterBill":
        result = ET.SubElement(body, "GetWaterBillResponse")
        ET.SubElement(result, "BillRef").text = f"AQ-{values.get('AccountNo', '')}"
        ET.SubElement(result, "AmountDue").text = f"{AMOUNT_DUE:.2f}"
    else:
        ref = values.get("PayLinkRef", "")
        result = ET.SubElement(body, "GetPaymentStatusResponse")
        ET.SubElement(result, "PaymentStatus").text = payments.get(ref, "pending")
        ET.SubElement(result, "ReceiptNo").text = f"AQ-R-{ref}"

    return Response(ET.tostring(response), media_type="text/xml")
