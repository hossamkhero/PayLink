"""Mock AquaCo SOAP-style XML service with a 2-4 second response and business faults."""

import os
import time
from xml.etree import ElementTree as ET

from fastapi import FastAPI, Request, Response

app = FastAPI(title="Mock AquaCo")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/soap")
async def soap(request: Request):
    time.sleep(float(os.getenv("AQUACO_DELAY_SECONDS", "3")))
    root = ET.fromstring(await request.body())
    operation = root.find(".//Body/*")
    name = operation.tag if operation is not None else ""
    values = {child.tag: child.text or "" for child in list(operation or [])}
    response = ET.Element("Envelope")
    body = ET.SubElement(response, "Body")
    amount_due = 120.00
    if name == "PayWaterBill" and float(values.get("PaymentAmount", "0")) > amount_due:
        fault = ET.SubElement(body, "Fault")
        ET.SubElement(fault, "Code").text = "AMOUNT_EXCEEDS_BILL"
        ET.SubElement(fault, "Message").text = "Payment amount exceeds the outstanding bill."
    elif os.getenv("AQUACO_MODE") == "refuse" and name == "PayWaterBill":
        fault = ET.SubElement(body, "Fault")
        ET.SubElement(fault, "Code").text = "BILL_REJECTED"
        ET.SubElement(fault, "Message").text = "AquaCo refused the payment."
    elif name == "GetWaterBill":
        result = ET.SubElement(body, "GetWaterBillResponse")
        ET.SubElement(result, "BillRef").text = f"AQ-{values.get('AccountNo', '')}"
        ET.SubElement(result, "AmountDue").text = str(amount_due)
    elif name == "PayWaterBill":
        result = ET.SubElement(body, "PayWaterBillResponse")
        ET.SubElement(result, "ReceiptNo").text = f"AQ-R-{values.get('BillRef', '')}"
    else:
        result = ET.SubElement(body, "GetPaymentStatusResponse")
        ET.SubElement(result, "PaymentStatus").text = "paid"
        ET.SubElement(result, "ReceiptNo").text = f"AQ-R-{values.get('PayLinkRef', '')}"
    return Response(ET.tostring(response), media_type="text/xml")
